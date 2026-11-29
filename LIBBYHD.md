# Libby: the LibbyHD edition of Odysseus

This fork adds a thin LibbyHD layer on top of upstream Odysseus. Everything
else is unchanged, so upstream fixes keep merging cleanly. Odysseus is
AGPL-3.0; keep `LICENSE` and the upstream credits.

## What the layer changes

| Area | Files |
| --- | --- |
| Home board at `/home` (Now, Today, Family, Inbox, To do, Connections, status strip) | `static/libby/*`, one route in `app.py` |
| Name "Libby", sign-in page, app icon start page | `static/index.html`, `static/login.html`, `static/manifest.json` |
| Default theme `libby` (ink + gold) and sans font | `static/js/theme.js`, `static/css/00-tokens.css` |
| "Libby" assistant persona (family rules: cite sources, never merge the boys, ask before acting) | `static/js/presets.js` |
| `/?ask=` pre-fills chat from the board; `/?libby=models` and `/?libby=connectors` open Settings | `static/app.js` |

The board only reads this server's own APIs. A source that fails shows
"could not load", never an empty list. It has no sample data.

## Run it on your computer

Same as upstream (see `README.md`), then open `http://localhost:7000/home`
(or the port you set with `APP_PORT`). On a phone or tablet, "Add to Home
Screen" opens straight to the board.

## Connect things (each takes a minute, all free)

1. **Gemini.** Get a free key at aistudio.google.com, then type
   `/setup gemini <your key>` in chat. The key is stored by the app, never in code.
2. **Cloudflare Workers AI** (optional, free daily allowance). Settings →
   Added models → add an OpenAI-compatible endpoint with URL
   `https://api.cloudflare.com/client/v4/accounts/<account id>/ai/v1` and a
   Workers AI API token.
3. **Gmail.** In `.env`, set `GOOGLE_OAUTH_CLIENT_ID` and
   `GOOGLE_OAUTH_CLIENT_SECRET` from the "Life OS web" client, and add
   `http://localhost:7000/api/email/oauth/google/callback` as a redirect URI on
   that client. Then Email → add account → Connect with Google.
4. **Google Drive.** Settings → Integrations → add a Google Drive MCP server.
   Not wired up yet: this is the next step of the plan.

## Keeping up with upstream

```sh
git remote add upstream https://github.com/odysseus-dev/odysseus.git
git fetch upstream && git merge upstream/dev
```

Conflicts, if any, will be in the small set of files listed above.
