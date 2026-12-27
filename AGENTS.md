# Clutch — Steerable macOS Web Extraction MCP App

## 1. Goal
Build a zero-Terminal, distributable macOS menu bar app (`Clutch.app`, bundle ID `dev.clutch.app`) wrapping **Scrapling** (`scrapling[all]`) as an MCP server (`clutch-mcp`) with a human-in-the-loop **"Steer & Hand Back"** window for 2FA, SSO logins, and CAPTCHAs.
- Tier 1: Fast HTTP (`Fetcher`) with TLS impersonation, cached session cookies, ad/tracker/prompt-injection stripping, and clean Markdown output. Auto-escalate to Tier 2 on 401/403/429, Cloudflare/Turnstile markers, or JS-shell DOMs.
- Tier 2: Headless stealth browser (`StealthySession`) with domain `state.json` persistence. Detect login/2FA/challenge flows; auto-escalate to Tier 3 if `allow_auto_steer=True` or return `STEERING_REQUIRED`.
- Tier 3: Human steering handoff ("Clutch Mode"). Save/close headless context to avoid Chromium `SingletonLock` collisions, notify macOS menu bar host via localhost IPC (`/ipc/steer-start`), launch visible Chrome (`headless=False`, `real_chrome=True`, preferring `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` with guided fallback), await `/ipc/steer-complete` (or window close), persist `state.json` to `~/Library/Application Support/Clutch/sessions/<domain>/state.json`, extract the unlocked page as Markdown, and resolve the pending MCP tool call.

## 2. MCP Clients & Configs
Safely merge/remove `"clutch"` without clobbering existing servers:
- Antigravity global: `~/.gemini/config/mcp_config.json` (and dev workspace `.agents/mcp_config.json` with `"timeout": 300000`)
- Claude Desktop: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Cursor: `~/.cursor/mcp.json`
Support both `stdio` (`Clutch.app/Contents/MacOS/clutch-mcp`) and local Streamable HTTP (`127.0.0.1:<port>/mcp`).

## 3. Workspace Layout
- `/engine`: Python 3.11+ via `uv` (`clutch-engine`, entry `clutch-mcp`), `mcp`, `scrapling[all]`, `uvicorn`/`starlette`, localhost IPC endpoints.
- `/macos-app`: SwiftUI `MenuBarExtra` (macOS 14+) + floating `NSPanel` HUD ("Hand Back to AI" / "Cancel"), status (`Cruising`, `Fetching`, `Manual Steering`), client toggles, session vault list (`~/Library/Application Support/Clutch/`).
- `/scripts/build_clutch_dmg.sh`: PyInstaller (`--onedir`, `arm64`) freeze, `Clutch.app` assembly, ad-hoc signing (`codesign --sign -`, parameterized `APPLE_SIGN_IDENTITY` & notarization hooks), and `dist/Clutch.dmg`.

## 4. MCP Tools (7)
1. `fetch_markdown(url, css_selector=None, force_browser=False, allow_auto_steer=True, country=None, language=None)`
2. `extract_elements(url, selector, selector_type="css", attributes=None, country=None, language=None)`
3. `batch_fetch(urls, css_selector=None, max_concurrency=5, country=None, language=None)`
4. `request_human_steering(url, instruction_for_user="Please sign in or complete 2FA, then click Hand Back.", country=None, language=None)`
5. `manage_sessions(action="list"|"clear", domain=None)`
6. `open_page(url, find=None, allow_auto_steer=True, country=None, language=None)`
7. `act_on_page(page_id, steps, find=None)`: looking around runs at once, changes need approval in the app, serious steps are handed to the user

## 5. Security & Guardrails
- Block SSRF targets (`localhost`, `127.0.0.0/8`, `169.254.0.0/16`, `10.0.0.0/8`, `192.168.0.0/16`, `file://`).
- Never return raw cookies, `state.json` payloads, passwords, or 2FA codes in tool outputs or logs.
- Route `stdio` logs strictly to `stderr` or `~/Library/Logs/Clutch/`.

## 6. Autonomous Execution Protocol (Run Until Done)
- Do NOT pause for plan review or milestone check-ins. Self-resolve errors, log assumptions in `DECISIONS.md`, and continue.
- Inspect installed `scrapling` APIs directly in `.venv` before writing wrappers.
- In automated tests, mock/programmatically trigger `/ipc/steer-complete` so tests never hang.
- Default to ad-hoc signing in `/scripts/build_clutch_dmg.sh` so packaging succeeds without paid Apple credentials.
- Return only when ALL pass: (1) `pytest` covers Tier 1, Tier 2, Tier 3 handoff + `state.json`, SSRF, and secret isolation; (2) `.agents/mcp_config.json` is wired and server responds; (3) `swift build` succeeds in `/macos-app`; (4) `/scripts/build_clutch_dmg.sh` produces `dist/Clutch.app` and `dist/Clutch.dmg`.
