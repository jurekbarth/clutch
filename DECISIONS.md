# Decisions

Assumptions made while building from `AGENTS.md`, and where the result differs from it.

## Differences from the spec

| Topic | What was done | Why |
| --- | --- | --- |
| Antigravity timeout | Writes `timeoutSeconds: 300` next to the requested `timeout: 300000` | Antigravity documents only `timeoutSeconds` (default 180). `timeout` alone would cut off steering. |
| `manage_sessions("clear")` without a domain | Returns `DOMAIN_REQUIRED`. `domain="all"` clears everything | A model that forgets an argument should not delete every sign-in. |
| Blocked addresses | Everything that is not public: also `172.16/12`, CGNAT, IPv6 local, IPv4 embedded in IPv6, `.local`, and names that resolve to any of these | The listed ranges leave gaps. |
| HTTP and IPC access | Every request needs a bearer token from `~/Library/Application Support/Clutch/token` | The port can read signed-in pages. Other accounts, sandboxed apps and websites can reach 127.0.0.1. |
| `StealthySession` | Uses `AsyncStealthySession`, the same class for asyncio | The MCP server is async. |
| Captchas | Scrapling's `solve_cloudflare` stays off. Clutch waits up to 8 s for a check to clear, then asks the user | The spec gives captchas to the person. |

## Clients added after the spec

- **Claude Code** (`~/.claude.json`, user scope). Running sessions rewrite this file constantly, so Clutch changes it through `claude mcp add-json` and `claude mcp remove`. It edits the file itself only if the command is not found.
- **Codex** (`~/.codex/config.toml`). Edited with `tomlkit`, which keeps comments and layout. `tool_timeout_sec` is 300 because the default of 60 would cut off steering.
- **Tool annotations.** The fetch tools are marked read-only, so Codex runs them without asking. `request_human_steering` and `manage_sessions` are not, so `codex exec`, which cannot ask, refuses them.

## Architecture

- **One hub, many engines.** Each stdio client starts its own `clutch-mcp`. The app runs `clutch-mcp serve`, which hosts `/mcp` and `/ipc/*`. Engines announce steering there and poll for the answer. If the app is closed, the engine opens it. If it cannot, closing the browser window still completes the handoff.
- **No shared browser profile.** Every browser gets a temporary profile, and `state.json` carries the session. This rules out `SingletonLock` collisions.
- **Guard proxy.** Playwright does not intercept redirect hops, so headless traffic goes through an in-process proxy that resolves, checks and dials each address itself. This also stops DNS rebinding. TLS is not decrypted.
- **No guard in the steering window.** The user drives, and company sign-in pages often use private addresses. The final URL is checked before any content is returned.
- **Steering outlives the tool call.** After 285 s the call returns `STEERING_PENDING`, the window stays open (15 min at most), and the next call joins it.
- **Vault key.** Sessions are stored per registrable domain (`app.example.co.uk` is `example.co.uk`). The user agent is stored too, because some sites tie a session to it.
- **Launcher.** `Contents/MacOS/clutch-mcp` is a small Swift program that starts the engine in `Contents/Resources/engine`. Code signing does not allow PyInstaller's loose files in `Contents/MacOS`.

## Working on pages

- `open_page` keeps a page open in the background (10 minutes idle, at most 3). It returns Playwright's accessibility outline, where every element has a ref. `act_on_page` runs steps on those refs.
- **The rules are in `policy.py`**, not in the prompt. Every step is LOOK (runs), CHANGE (approval) or HANDOVER (the user does it). They judge the element itself, including every label it has. Unclear means CHANGE, and a serious word always wins. English and German are covered well; French, Spanish, Italian and Dutch only for common words. Buttons in other languages count as CHANGE.
- **Approvals happen in the app**, which lists the exact steps and full texts. No answer means no. An allowed step is checked again right before it runs, and is skipped if the button has changed.
- "Allow for 15 Min" covers one host and never covers serious steps.
- **Serious steps** close the background page and reopen it in the visible window. Text that was typed but not saved is filled in again there.
- The site's own confirm pop-ups are answered with Cancel and reported.
- Values in password, code and card fields are masked in the outline and never typed by Clutch.
- **Limits.** The rules read labels, so a site that mislabels a button can fool them. An AI app with shell access runs as the user and could answer its own approvals. Files cannot be uploaded.

## Views from other countries

- `country` and `language` are optional on the four page tools. They set `Accept-Language`, the browser's language, time zone and geolocation.
- **Amazon ignores all of that** and goes by IP address (tested December 2026). Clutch sets its currency cookie and enters a central postcode in the "Deliver to" box. Belgium and the Netherlands have no postcode box and need none. If it fails, the result says so and the next request tries again.
- **No proxy or VPN.** Sites that insist on the IP address need the user to pick a country once, through `request_human_steering` with the same `country`.
- **Separate sessions**, stored as `sessions/<domain>@<country>/`. The user's own address, currency and sign-in are never touched. Clearing a domain also clears its views.
- Amazon.com often asks for an "I am human" check after the address changes. Clutch leaves that to the user.

## Updates

- **Sparkle** reads `appcast.xml` from the latest GitHub release once a day. A found update appears in the menu instead of a window, so it cannot interrupt a sign-in. Nothing is installed without a click.
- An update must match two signatures: the Developer ID, and an EdDSA key in the release Mac's keychain (account `dev.clutch.app`). Taking over the GitHub account is not enough to ship an update.
- **Every release needs `appcast.xml`.** If the latest release lacks it, installed copies find no updates.
- Ad hoc builds have no update address, so they never replace themselves.
- AI apps keep running the engine they started. After an update, the menu asks the user to restart them.

## Security choices

- Scrapling's defaults accept invalid certificates and grant geolocation. Both are turned off.
- Pages can echo cookies, so known session values are redacted from every tool result, along with form values.
- Logs mask query strings, cookies, tokens and passwords, including in tracebacks.
- Prompt-injection stripping is a filter, not a guarantee. It removes hidden text, invisible Unicode, chat tokens and "ignore previous instructions" phrases, and labels all content as untrusted.
- Text hidden by CSS is dropped, which includes collapsed accordions.

## Known limits

- `state.json` is protected by file permissions (0600), not encrypted. Any program running as the user can read it.
- Headless traffic connects directly and ignores a system-wide HTTP proxy.
- Passkeys stored in iCloud Keychain or a Chrome profile are not available in the temporary steering profile.
- The app does not bundle a browser. It needs Google Chrome.
- Scrapling is pinned to 0.5.4 because Clutch uses a few private attributes: `_async_curl_session`, `_browser_options`, and `Convertor._sanitize_for_ai`.
