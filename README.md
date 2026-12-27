<div align="center">
  <img src="docs/icon.png" width="128" alt="Clutch app icon: a steering wheel">
  <h1>Clutch</h1>
  <p><b>Your AI drives the web. You take the wheel when it hits a login.</b></p>
  <p>
    <a href="https://github.com/jurekbarth/clutch/releases/latest"><b>Download for Mac</b></a>
    · <a href="#get-started">Get started</a>
    · <a href="#privacy">Privacy</a>
  </p>
</div>

Ask your AI about your open invoices, your order status or your team's dashboard, and it usually gets stuck at the login page.

Clutch fixes that. When a site wants a password, a 2FA code or a captcha, a Chrome window opens on your Mac. You sign in, click **Hand Back to AI**, and your AI carries on with the page you unlocked. Your password never goes near the chat.

<div align="center">
  <img src="docs/hand-back.png" width="444" alt="The Clutch panel: You're steering example.com. Your AI asks: Please sign in so I can read your open invoices. Buttons: Cancel, Hand Back to AI">
</div>

## What you get

- **Pages behind a login.** Sign in once. Clutch remembers the session, so your AI can come back until the site signs you out.
- **Pages that need JavaScript.** Many web tools see an empty shell. Clutch opens the page in a real browser when it has to.
- **Clicks and forms.** Your AI can open menus, use filters and fill in forms. It asks before it changes anything, and leaves the serious clicks to you.
- **Local prices.** See a shop as if you were in another country: pounds on Amazon UK, dollars on Amazon US. Your own view stays as it is.
- **Clean answers.** Ads, trackers, menus and hidden text are stripped, so your AI reads the content and not the clutter.
- **One switch per app.** Works with Claude Desktop, Claude Code, Codex, Cursor and Antigravity. No Terminal, no config files.
- **You stay in charge.** You see which site is asking and why. Cancel any time, and delete saved sessions with a click.

## Try asking

> Use Clutch to read my GitHub notifications and tell me what needs a reply.

> Use Clutch to compare the three plans on this pricing page.

> Use Clutch to open App Store Connect and update the "What's New" text of my app in German and English.

> Use Clutch to compare the price of this Kindle on Amazon UK, seen from the UK, with Amazon Germany.

> Use Clutch to open our internal wiki page on onboarding and turn it into a checklist.

The last one works for wikis on the public internet. Clutch blocks addresses inside your private network.

## Get started

<img src="docs/menu.png" width="300" align="right" alt="The Clutch menu with a switch for each AI app and a list of saved sessions">

You need an Apple silicon Mac with macOS 14 or later, and [Google Chrome](https://www.google.com/chrome/).

1. [Download `Clutch.dmg`](https://github.com/jurekbarth/clutch/releases/latest), open it, and drag Clutch to Applications.
2. Open Clutch. A steering wheel appears in your menu bar.
3. Switch on the AI apps you use, then restart them.
4. Ask your AI to "use Clutch" to read a page.

The app is signed and notarized by Apple. macOS asks once whether you want to open it, as with any download.

Clutch checks for a new version once a day and shows it in the menu. You decide when to install it.

<br clear="right">

## How it works

Clutch always takes the lightest route that works:

1. **Fast request.** Most pages load in about a second.
2. **Background browser.** For pages built with JavaScript.
3. **You.** For logins, 2FA and captchas. Clutch doesn't try to solve captchas.

### Who clicks what

| | Examples | What happens |
| --- | --- | --- |
| **Looking around** | Menus, tabs, "Show more", filters, search, links | Your AI just does it, in the background |
| **Changes** | Typing, choosing, Save, Add | Clutch shows you the exact steps first. Allow them once, or on that site for 15 minutes |
| **Serious steps** | Buy, pay, send, submit, publish, delete, passwords | A Chrome window opens, and you do it yourself |

Clutch decides this by looking at the button, not by what your AI says. If a button is unclear, Clutch asks. It goes by labels, so on a site you don't trust, look closely before you allow anything.

### Seeing a site from another country

Your AI can ask for a page as seen from 21 countries, and in another language if you like. Clutch then uses that country's language, time zone and location. On Amazon it also sets the local currency and a local delivery address.

It doesn't hide where you are: sites still see your real IP address, and some go by that. If a site keeps showing the wrong country, ask your AI to open it for you in Clutch. Pick the country there once, and Clutch remembers it. Each country has its own session, so you aren't signed in there and your normal session never changes.

## Privacy

- **It runs on your Mac.** There is no Clutch account and no Clutch server. The daily update check only downloads a small file from GitHub, and you can turn it off.
- **Your AI gets the page, not the keys.** Passwords, codes and cookies are kept out of its answers and out of the logs.
- **It protects your network.** Pages can't use Clutch to reach your router, your Mac or other private addresses.
- **It filters traps.** Hidden text and "ignore your instructions" tricks are removed. No filter catches everything, so stay careful with sites you don't trust.

Two things to know before you sign in to something sensitive:

- What your AI reads goes to your AI provider, like anything else in your chat.
- Saved sessions are files only your Mac user can read, but they aren't encrypted. Programs you run could read them too.

## Good to know

- Clutch is new. If something breaks, please [open an issue](https://github.com/jurekbarth/clutch/issues).
- It can't upload files yet.
- Passkeys from iCloud or your usual Chrome profile aren't available in the sign-in window. Use a password and a code.
- Some sites limit automated access. Check their terms, especially for regular use.

---

## For developers

Clutch is an [MCP](https://modelcontextprotocol.io) server built on [Scrapling](https://github.com/D4Vinci/Scrapling), with a SwiftUI menu bar app.

| Tool | Purpose |
| --- | --- |
| `fetch_markdown` | Read a page as Markdown. Opens a window for you if needed |
| `open_page` | Open a page to work on, as an outline with a ref for every element |
| `act_on_page` | Click, type and choose on that page. Asks you before changes |
| `extract_elements` | Get elements by CSS selector or XPath |
| `batch_fetch` | Read up to 50 pages in parallel |
| `request_human_steering` | Ask you to unlock a page |
| `manage_sessions` | List or delete saved sessions |

Clients connect over stdio (`Clutch.app/Contents/MacOS/clutch-mcp`) or over local HTTP with an access key. Use **Copy HTTP Config** in the menu for the second.

```sh
cd engine && uv sync && uv run pytest     # engine and tests
swift build --package-path macos-app      # menu bar app
scripts/build_clutch_dmg.sh               # dist/Clutch.app and dist/Clutch.dmg, signed ad hoc
```

Connect this checkout to Antigravity and check that it answers:

```sh
engine/.venv/bin/clutch-mcp clients wire-workspace .
engine/.venv/bin/python scripts/verify_mcp.py .agents/mcp_config.json
```

`scripts/build_clutch_dmg.sh --release` signs with your Developer ID and has Apple notarize the app and the DMG. The script header lists the settings it needs.

To release a version, set it in `engine/pyproject.toml` and `engine/src/clutch_engine/__init__.py`, describe it in `RELEASE_NOTES.md`, build with `--release`, and publish both files. Installed copies find the update through `appcast.xml` in the latest release:

```sh
gh release create v0.3.0 dist/Clutch.dmg dist/appcast.xml --title "Clutch 0.3.0" --notes-file RELEASE_NOTES.md --latest
```

Data lives in `~/Library/Application Support/Clutch`, logs in `~/Library/Logs/Clutch`. Design notes and known limits are in [DECISIONS.md](DECISIONS.md).
