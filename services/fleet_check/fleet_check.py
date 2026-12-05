"""Libby nightly fleet + backup check (capability 1).

Collects FACTS only (Toshiba local, Lenovo and Mac over existing SSH keys),
decides pass/fail with fixed rules, asks the local model (Ollama) only to
phrase the failures in <= 3 lines, sends one Libby banner if anything failed,
and appends a journal line.  Read-only on every machine.  Never touches the
Seagate (Lenovo E:).

Run:  venv\\Scripts\\pythonw.exe services\\fleet_check\\fleet_check.py [--no-banner]
Out:  logs\\fleet_check\\YYYY-MM-DD.json  and  logs\\fleet_check\\journal.jsonl
Added 2026-12-03 by Claude.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT_DIR = REPO / "logs" / "fleet_check"
NOTIFY = Path(r"C:\Users\Administrator\libby_notify.ps1")
OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen2.5:1.5b"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: never flash a console

# Task results Windows uses for "fine": 0 ok, 0x41301 running, 0x41303 never run yet,
# 0x41306 terminated by user, 0x41325 queued.
WIN_OK = {0, 0x41301, 0x41303, 0x41306, 0x41325}
# Vendor / OS tasks we don't own: ignored.
VENDOR = ("Lenovo", "OneDrive", "Google", "MicrosoftEdge", "Adobe", "ActionCenter",
          "SoftLanding", "Printer Health", "RunPlatformExperienceHelper", "RTKCPL",
          "NvTm", "Intel", "Opera", "Dropbox", "CCleaner", "Zoom", "npcapwatchdog")
MIN_FREE_GB = 5
MIN_FREE_PCT = 5
STALE_HOURS = 26

# PowerShell run on each Windows box.  Prints one JSON object.
WIN_PS = r"""
$ProgressPreference='SilentlyContinue'
$tasks = Get-ScheduledTask | ? { $_.TaskPath -eq '\' -and $_.State -ne 'Disabled' } | % {
  $i = $_ | Get-ScheduledTaskInfo
  [pscustomobject]@{ name=$_.TaskName; state="$($_.State)"; last_result=[int64]$i.LastTaskResult;
    last_run= if($i.LastRunTime -and $i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToString('s')}else{$null} }
}
$disks = Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ? { $_.DeviceID -ne 'E:' -or $env:COMPUTERNAME -ne 'KELLSIE-LAPTOP' } | % {
  [pscustomobject]@{ drive=$_.DeviceID; label=$_.VolumeName; size_gb=[math]::Round($_.Size/1GB,1); free_gb=[math]::Round($_.FreeSpace/1GB,1) } }
$os = Get-CimInstance Win32_OperatingSystem
$fresh = @{}
foreach($p in (@'
__FRESH__
'@ -split "`n" | ? { $_.Trim() })){
  $p=$p.Trim(); $n = $null
  if(Test-Path -LiteralPath $p){ $n = Get-ChildItem -LiteralPath $p -Recurse -File -ea 0 | sort LastWriteTime -desc | select -First 1 }
  $fresh[$p] = if($n){ $n.LastWriteTime.ToString('s') } else { $null }
}
[pscustomobject]@{ host=$env:COMPUTERNAME; tasks=@($tasks); disks=@($disks);
  ram_free_mb=[int]($os.FreePhysicalMemory/1KB); ram_total_mb=[int]($os.TotalVisibleMemorySize/1KB); fresh=$fresh } | ConvertTo-Json -Depth 5 -Compress
"""

MAC_SH = r"""
echo '{"host":"'"$(hostname)"'",'
echo '"agents":['
first=1
for f in ~/Library/LaunchAgents/*.plist; do
  label=$(basename "$f" .plist)
  line=$(launchctl list | awk -v l="$label" '$3==l {print $1" "$2}')
  [ -z "$line" ] && continue
  set -- $line
  [ $first -eq 0 ] && echo ','; first=0
  printf '{"label":"%s","pid":"%s","last_exit":%s}' "$label" "$1" "${2:-0}"
done
echo '],'
df -k / /System/Volumes/Data 2>/dev/null | awk 'NR>1 {printf "%s{\"mount\":\"%s\",\"free_gb\":%.1f,\"size_gb\":%.1f}", (n++?",":"\"disks\":["), $NF, $4/1048576, $2/1048576} END {print "],"}'
pg=$(vm_stat | awk '/page size of/ {print $8}'); fr=$(vm_stat | awk '/Pages free|Pages inactive|Pages speculative/ {gsub("\\.","",$NF); s+=$NF} END {print s}')
echo '"ram_free_mb":'$(( fr * pg / 1048576 ))','
ios=$(stat -f '%m' ~/LIBBYHD_WORKSPACE/ios_sync/state 2>/dev/null)
log=$(stat -f '%m' ~/LIBBYHD_WORKSPACE/ios_sync/logs/launchd.out.log 2>/dev/null)
echo '"ios_sync_newest_out_epoch":'${ios:-null}',"ios_sync_last_log_epoch":'${log:-null}'}'
"""

# Backup destinations found in the 2026-12-03 recon.
TOSHIBA_FRESH = [r"C:\Users\Administrator\AppData\Roaming\iMazing",
                 r"H:\My Drive\iMazing.Backups\LIBBY_SMS_LAST_EXPORT_OK.txt"]
LENOVO_FRESH: list[str] = []   # Lenovo's iMazing backups live on the damaged Seagate: not read.


def ps_encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode()


def run(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    # Windows OpenSSH hangs when its output is a pipe, so capture via temp files.
    import tempfile
    try:
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as o, \
             tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as e:
            p = subprocess.run(cmd, stdout=o, stderr=e, stdin=subprocess.DEVNULL, timeout=timeout,
                               creationflags=NO_WINDOW if sys.platform == "win32" else 0)
            o.seek(0); e.seek(0)
            return p.returncode, o.read(), e.read()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def win_facts(remote: str | None, fresh: list[str]) -> dict:
    script = WIN_PS.replace("__FRESH__", "\n".join(fresh) or " ")
    ps = ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", ps_encoded(script)]
    cmd = ps if remote is None else ["ssh", "-n", "-o", "BatchMode=yes", remote, " ".join(ps)]
    rc, out, err = run(cmd, timeout=180)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"error": f"unreachable or bad output (rc={rc}): {err.strip()[-200:]}"}


def mac_facts() -> dict:
    # Ship the script base64-encoded: Windows command-line quoting mangles it otherwise.
    b64 = base64.b64encode(MAC_SH.encode()).decode()
    # Write output to a file first: something on the Mac otherwise holds the SSH channel open.
    remote = (f"echo {b64} | base64 -D > /tmp/libby_fleet_check.sh; "
              "/bin/bash /tmp/libby_fleet_check.sh >/tmp/libby_fleet_check.json 2>/dev/null </dev/null; "
              "cat /tmp/libby_fleet_check.json")
    rc, out, err = run(["ssh", "-n", "-o", "BatchMode=yes", "mac", remote], timeout=120)
    try:
        return json.loads(out)
    except Exception:  # noqa: BLE001
        return {"error": f"unreachable or bad output (rc={rc}): {err.strip()[-200:]}"}


def http_ok(url: str, timeout: int = 10) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def age_hours(iso_or_epoch) -> float | None:
    if iso_or_epoch in (None, ""):
        return None
    if isinstance(iso_or_epoch, (int, float)):
        t = dt.datetime.fromtimestamp(iso_or_epoch)
    else:
        t = dt.datetime.fromisoformat(str(iso_or_epoch))
    return round((dt.datetime.now() - t).total_seconds() / 3600, 1)


def judge(facts: dict) -> list[str]:
    """Fixed rules. The model never decides pass/fail."""
    fails: list[str] = []
    for name in ("toshiba", "lenovo"):
        f = facts[name]
        if "error" in f:
            fails.append(f"{name}: {f['error']}")
            continue
        for t in f.get("tasks", []):
            if t["name"].startswith(VENDOR):
                continue
            r = t["last_result"] & 0xFFFFFFFF
            if r not in WIN_OK:
                fails.append(f"{name} task '{t['name']}' last result 0x{r:X} (last run {t['last_run']})")
        for d in f.get("disks", []):
            if d["size_gb"] and (d["free_gb"] < MIN_FREE_GB or d["free_gb"] / d["size_gb"] * 100 < MIN_FREE_PCT):
                fails.append(f"{name} disk {d['drive']} low: {d['free_gb']} GB free of {d['size_gb']}")
    m = facts["mac"]
    if "error" in m:
        fails.append(f"mac: {m['error']}")
    else:
        for a in m.get("agents", []):
            if a.get("last_exit", 0) not in (0, None):
                fails.append(f"mac agent '{a['label']}' last exit {a['last_exit']}")
        for d in m.get("disks", []):
            if d["mount"] == "/System/Volumes/Data" and d["free_gb"] < MIN_FREE_GB * 2:
                fails.append(f"mac disk low: {d['free_gb']} GB free")
        age = age_hours(m.get("ios_sync_last_log_epoch"))
        if age is None or age > STALE_HOURS:
            fails.append(f"mac iOS sync log not updated for {age} h")
    if not facts["libby_health_ok"]:
        fails.append("Libby /api/health is not 200")
    if not facts["ollama_ok"]:
        fails.append("Ollama on the Toshiba is not answering")
    for p, when in (facts["toshiba"].get("fresh") or {}).items():
        a = age_hours(when)
        if a is None or a > STALE_HOURS:
            fails.append(f"backup destination stale or missing: {p} (newest {when})")
    return fails


def summarise(fails: list[str]) -> tuple[str, float]:
    prompt = ("Summarise this list of failed checks in at most 3 short lines for a phone banner. "
              "Use only words and names from the list. Do not guess causes. Do not add anything that is "
              "not in the list. No greeting, no advice, no markdown.\nFAILED CHECKS:\n- "
              + "\n- ".join(fails[:40]))
    t0 = time.time()
    sys.path.insert(0, str(REPO / "services" / "model_router"))
    import router  # local first, Gemini only if a key is in Credential Manager
    force = "--force-cloud" in sys.argv
    r = router.route("nightly_fleet_summary", prompt, force_cloud=force,
                     validate=lambda o: len(o.get("text", "")) < 600)
    text = ((r["output"] or {}).get("text") or "") if r["output"] else ""
    if not text:   # model gave nothing usable: plain facts instead
        text = "; ".join(fails[:3])
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:3]
    tag = f" [model: {r['source']}{', flagged' if r['flagged'] else ''}]"
    return f"{len(fails)} checks failed. " + " ".join(lines) + tag, round(time.time() - t0, 1)


def banner(text: str) -> str:
    msg = text.replace('"', "'")[:300]
    rc, out, err = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                        str(NOTIFY), "-Body", msg, "-Title", "Libby nightly check", "-Tag", "fleet-check"], timeout=60)
    return (out or err).strip()[-300:]


def main() -> int:
    t_start = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    facts = {
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "toshiba": win_facts(None, TOSHIBA_FRESH),
        "lenovo": win_facts("lenovo", LENOVO_FRESH),
        "mac": mac_facts(),
        "libby_health_ok": http_ok("http://127.0.0.1:7000/api/health"),
        "ollama_ok": http_ok(f"{OLLAMA}/api/version"),
    }
    fails = judge(facts)
    summary, model_s = ("", 0.0)
    if fails:
        summary, model_s = summarise(fails)
    sent = None
    if fails and "--no-banner" not in sys.argv:
        sent = banner(summary or f"{len(fails)} checks failed")
    result = {**facts, "failures": fails, "summary": summary, "model_seconds": model_s,
              "banner_result": sent, "total_seconds": round(time.time() - t_start, 1)}
    day = dt.date.today().isoformat()
    (OUT_DIR / f"{day}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with open(OUT_DIR / "journal.jsonl", "a", encoding="utf-8") as j:
        j.write(json.dumps({"at": facts["checked_at"], "ok": not fails, "failures": len(fails),
                            "summary": summary, "banner": bool(sent), "seconds": result["total_seconds"]}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
