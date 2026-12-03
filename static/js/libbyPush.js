// LibbyHD: turn on Libby push banners for this device.
// iPhone/iPad: works only inside the Libby app added to the Home Screen
// (iOS 16.4+), and the permission prompt must come from a tap, so we show a
// small card with a button instead of prompting on load.
(function () {
  const DISMISS_KEY = 'libbyPushDismissedAt';
  const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const standalone = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

  function b64ToBytes(s) {
    const pad = '='.repeat((4 - (s.length % 4)) % 4);
    const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(raw, c => c.charCodeAt(0));
  }

  async function registration() {
    return (await navigator.serviceWorker.getRegistration('/static/')) ||
      navigator.serviceWorker.register('/static/sw.js?v=20261203push1');
  }

  async function subscribe() {
    const reg = await registration();
    const { key } = await (await fetch('/api/push/vapid-public-key', { credentials: 'same-origin' })).json();
    let sub = await reg.pushManager.getSubscription();
    if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
    const device = isIOS ? (standalone ? 'iPhone app' : 'iPhone Safari') : navigator.platform || 'browser';
    const r = await fetch('/api/push/subscribe', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ subscription: sub.toJSON(), device }),
    });
    if (!r.ok) throw new Error('Could not save this device');
    return sub;
  }

  async function enable() {
    const perm = await Notification.requestPermission();
    if (perm !== 'granted') throw new Error('Notifications were not allowed');
    await subscribe();
    await fetch('/api/push/test', { method: 'POST', credentials: 'same-origin' });
  }

  function card() {
    if (document.getElementById('libby-push-card')) return;
    const el = document.createElement('div');
    el.id = 'libby-push-card';
    el.setAttribute('role', 'dialog');
    el.style.cssText = 'position:fixed;left:16px;right:16px;bottom:calc(16px + env(safe-area-inset-bottom));' +
      'max-width:420px;margin:0 auto;z-index:99999;background:#171a21;color:#e8eaed;border:1px solid #2a2f3a;' +
      'border-radius:14px;padding:14px 16px;box-shadow:0 10px 30px rgba(0,0,0,.45);font:14px/1.4 system-ui,-apple-system,sans-serif;' +
      'display:flex;gap:12px;align-items:center';
    el.innerHTML = '<img src="/static/icons/icon-192.png" alt="" style="width:40px;height:40px;border-radius:9px;flex:none">' +
      '<div style="flex:1;min-width:0"><div style="font-weight:600">Get alerts from Libby</div>' +
      '<div id="libby-push-msg" style="color:#9aa0a6;font-size:13px">Banners when backups and other jobs finish.</div></div>' +
      '<button id="libby-push-on" style="flex:none;background:#3b82f6;color:#fff;border:0;border-radius:9px;padding:8px 14px;font-weight:600">Turn on</button>' +
      '<button id="libby-push-x" aria-label="Not now" style="flex:none;background:none;border:0;color:#9aa0a6;font-size:20px;padding:0 4px">×</button>';
    document.body.appendChild(el);
    el.querySelector('#libby-push-x').onclick = () => {
      try { localStorage.setItem(DISMISS_KEY, String(Date.now())); } catch (_) {}
      el.remove();
    };
    el.querySelector('#libby-push-on').onclick = async () => {
      const msg = el.querySelector('#libby-push-msg');
      try {
        await enable();
        msg.textContent = 'Done. A test banner is on its way.';
        el.querySelector('#libby-push-on').remove();
        setTimeout(() => el.remove(), 4000);
      } catch (e) {
        msg.textContent = (e && e.message) || 'Something went wrong';
      }
    };
  }

  async function init() {
    if (!supported) return;
    if (isIOS && !standalone) return; // iOS: only the Home Screen app can receive push
    if (Notification.permission === 'denied') return;
    try {
      const reg = await registration();
      const sub = await reg.pushManager.getSubscription();
      if (Notification.permission === 'granted' && sub) { subscribe().catch(() => {}); return; }
    } catch (_) { /* fall through to the card */ }
    let dismissed = 0;
    try { dismissed = Number(localStorage.getItem(DISMISS_KEY) || 0); } catch (_) {}
    if (Date.now() - dismissed < 7 * 864e5) return;
    card();
  }

  window.libbyPush = { enable, subscribe, showCard: card };
  if (document.readyState === 'complete') setTimeout(init, 1500);
  else window.addEventListener('load', () => setTimeout(init, 1500));
})();
