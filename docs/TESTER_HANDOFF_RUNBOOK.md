# First Tester Handoff Runbook (Windows `v0.1.8`)

> **Scope:** End-to-end operator checklist, copy-pasteable tester welcome message, structured 10-minute tester rubric, local parity-testing flow, and post-handoff key/budget operations for Windows builds of **WoW Companion**.
> **Verification scope** — Run these checks against this candidate. The earlier v0.1.7 checks do not verify the new menus, search or installer. Clean-machine installation, live AI responses, billing, real game data and a multi-person Discord call still require live testing.

---

## 1. Operator Pre-Flight (Before You Message Your Tester)

### A. Stand up the Sponsored API Gateway & mint a capped key
Follow [docs/API_GATEWAY_AND_BYOK.md](API_GATEWAY_AND_BYOK.md) to deploy `gateway/cloudflare-worker/` to Cloudflare Workers + D1 (keep `wrangler.toml` local and gitignored).

Mint one revocable, USD-capped tester key (for example a $5.00 cap, 30-day expiry):

```console
curl -X POST https://your-gateway.example.workers.dev/admin/keys \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"label":"tester-01","budget_usd":5.0,"rpm_limit":30,"protocol":"openai","expires_days":30}'
```

Save the returned:
- `key_id` (keep privately so you can inspect spend, top up, or revoke later)
- `invite_token` (starts with `wfh1:...` — this is the single string you DM to your tester)

> **Security rule:** Never post a `wfh1:...` token, admin bearer token, or real gateway URL into this public repo, a GitHub issue/PR, or a public chat channel. Send `wfh1:...` only in a private 1:1 DM.

### B. Build (or tag) the Windows `v0.1.8` release package
Local build on Windows (requires `pyinstaller` and Inno Setup 6):

```powershell
.venv\Scripts\python.exe -m pip install -e ".[chat]"
.venv\Scripts\python.exe scripts/build_windows.py --require-installer
```

After review and merge to main, trigger the automated GitHub Release workflow ([release.yml](../.github/workflows/release.yml)) by tagging and pushing:

```console
git tag -a v0.1.8 -m "WoW Companion 0.1.8"
git push origin v0.1.8
```

Confirm all three artifacts exist and match `dist/SHA256SUMS.txt`:
- `WoWCompanion-Setup-v0.1.8.exe` — per-user Windows installer (**recommended for testers**; installs to `%LOCALAPPDATA%\Programs\WoWCompanion`, no admin/UAC prompt).
- `WoWCompanion-win64-v0.1.8.zip` — portable archive (extract anywhere and run `WoWCompanion.exe`).
- `SHA256SUMS.txt` — SHA-256 checksums for verification.

### C. Run a 2-minute parity test on your own Windows PC first
Your repo checkout uses `<repo>\.runtime\`, while the packaged app uses `%LOCALAPPDATA%\WoWForeverHelper\` (or `WFH_DATA_DIR`), so installing it on your dev PC will not disturb your repo state.

1. **Install parity:** Run `dist\WoWCompanion-Setup-v0.1.8.exe` and verify both Start Menu shortcuts appear:
   - **WoW Companion** (Beginner mode with What next? and Dungeon prep)
     - Check a fresh solo suggestion with the observer off. Let the log expire and check the refresh hint.
     - Ask for a dungeon briefing for your role. Check the named mechanic against the correct edition and source.
     - Confirm mask placement first. With Snap on send enabled, ask a factual text question on a supported route. Verify the answer links to a relevant source. Check that a screen-only question skips the extra search.
     - Confirm the packaged Live voice dialog explains the source install requirement.
   - **WoW Companion (Simple Chat)** (minimal chat-only window with Quick / Medium / Thinking and a fresh session on every launch/relog)
2. **Clean-room tester parity (hides Python and local `claude`/`codex`/`agy` CLIs):**
   ```powershell
   .venv\Scripts\python.exe scripts/parity_test_windows.py
   ```
   Pass `--simple` to test **Simple Chat** clean-room, or `--use-dist` to run `dist\WoWCompanion\WoWCompanion.exe` without installing first. Verify:
   - The **Connect AI access to get started** banner appears on launch.
   - Pasting a test `wfh1:...` token (or BYOK key) auto-fills the fields, saves encrypted via Windows DPAPI, checks credit balance, and immediately dismisses the setup banner.
   - Replies render cleanly in Classic theme, **Settings → Appearance → Interface & text size…** scales fonts smoothly, and a reply containing `---` folds cleanly under **More / Less** (`Alt+M`).
   - Live WoW capture (with WoW open in Windowed or Windowed Fullscreen) works with zero Python on `PATH`.

---

## 2. Copy-Paste Welcome Message for Your First Tester

Send the installer link (or `WoWCompanion-Setup-v0.1.8.exe`) and send the `wfh1:...` invite token in a separate private DM:

> Hey! Ready for you to try **WoW Companion v0.1.8** on Windows.
>
> **1. Install (~30 seconds)**
> - Download and run `WoWCompanion-Setup-v0.1.8.exe` (no admin rights needed — installs per-user into your LocalAppData folder).
> - Because preview builds aren't code-signed yet, Windows SmartScreen will say *"Windows protected your PC"* — click **More info → Run anyway**.
>
> **2. Connect your tester key (~30 seconds)**
> - Launch **WoW Companion** from the Start Menu (there's also **WoW Companion (Simple Chat)** if you just want a dead-simple chat window with Quick / Medium / Thinking and a fresh chat every relog).
> - Click **Connect AI access…** on the welcome banner (or click the **gear icon `⚙`** at the top-right of the window → **AI access & API key…**).
> - Make sure **Tester / Sponsored Key** is selected at the top, then click **Paste** to paste the `wfh1:...` invite token I'm sending in the next message. It fills in the server automatically and encrypts your key locally with Windows DPAPI.
> - Click **Apply default WoW chat-box mask** (blacks out your bottom-left WoW chat box locally before any screenshot is sent), tick the privacy confirmation, and click **Save & Activate**.
> - You can see your remaining credit balance anytime under **`⚙` → AI access & API key…** (it's capped on my end so you can't accidentally run up a bill).
>
> **3. Optional read-only WoW addon (recommended)**
> - Open **Settings → Game & setup → WoW setup & addon health…**, click **Install addon** for your WoW edition, then type `/reload` in WoW.
> - The addon is strictly read-only — it only exports your level, zone, active quests, and coordinates to SavedVariables. Zero automation, zero game input, zero memory reading.
>
> **4. Helpful shortcuts & tweaks**
> - **Settings → Appearance → Interface & text size…**: pick **Classic** or **Modern Synth**, scale text from 80%–200%, or click **Match my game** to match WoW's own font size.
> - Long answers stay short up front — click **More** (or press **Alt+M**) to expand extra detail without spending another AI call, and click any `Copy: /wpin …` button to copy map pins/commands in one click.
> - **Ctrl+Alt+H** hides or brings the companion back while playing (keep WoW in Windowed or Windowed Fullscreen).
> - **Sending feedback anytime:** Type `/feedback <note>`, `/bug <note>`, or just say it in plain language in chat (for example, *"send feedback that scouts stayed after I left Elwynn"*), or open **`⚙` → Send feedback…** to pick a category/feature area and preview the exact sanitized behavioral context before sending. It uses **zero AI credit** and automatically scrubs paths, keys, and personal info (never attaches screenshots).
> - Everything is advice-only and observation starts **paused** until you click **Start Observing**.

---

## 3. Structured 10-Minute Tester Rubric

Ask your first tester to walk through these checks during a normal play session and share quick notes:

| # | Check | What "good" looks like |
|---|---|---|
| 1 | **Install & SmartScreen** | Installer finishes without UAC prompt; both Start Menu shortcuts appear; no black console window flashes. |
| 2 | **AI Access onboarding** | Welcome banner opens AI Access dialog; pasting `wfh1:...` auto-fills endpoint + protocol; **Test & Check Credit** shows remaining USD balance; banner disappears on save. |
| 3 | **Readability & DPI scaling** | Classic theme is crisp next to WoW on their monitor scaling; **Settings → Appearance → Interface & text size… → Match my game** picks a comfortable size without clipping controls. |
| 4 | **Simple Chat mode** | Launch **WoW Companion (Simple Chat)** (or toggle in Settings): only `Quick / Medium / Thinking` + `New chat` show; asking a WoW question returns a crisp answer; relaunching or switching characters starts a fresh chat. |
| 5 | **Reply register & More/Less** | Answers give the direct next step first; extra detail hides behind **More** (`Alt+M`) and expands instantly with no extra latency; **Ctrl+F** finds text even inside collapsed detail; `/wpin` or command copy buttons work. |
| 6 | **Read-only addon & snapshot** | **Settings → Game & setup → WoW setup… → Install addon** succeeds; after `/reload` in WoW, zone/level/quests show up in the context ribbon. |
| 7 | **Privacy mask & Start Observing** | 1-click chat-box mask saves cleanly; clicking **Start Observing** detects WoW (Windowed Fullscreen) without stealing focus; clicking **Pause** stops observation cleanly. |
| 8 | **Restart / Upgrade durability** | Closing and reopening **WoW Companion** keeps the saved DPAPI key, privacy masks, and text size intact. |

### Five high-signal feedback questions to ask
1. Where did you hesitate for more than 10 seconds during install or first-run setup?
2. Was the text size and Classic palette easy to scan at a glance next to WoW?
3. Did answers feel concise enough during active play, and did **More / Less** feel natural or hidden?
4. Did **Simple Chat** vs. **Beginner mode** make sense, and which one did you keep open while playing?
5. Was anything noisy, slow, or unexpectedly clipped on your monitor?

---

## 4. Operator Monitoring, Top-Ups, Upgrades & Revocation

All admin endpoints require `Authorization: Bearer <ADMIN_TOKEN>` against your deployed Cloudflare Worker:

- **Check spend and turn counts per tester and tier (`kickoff` / `vision` / `scout` / `main`):**
  ```console
  curl https://your-gateway.example.workers.dev/admin/usage \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```
- **Top up a tester's credit cap (e.g. add $5.00):**
  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/keys/<KEY_ID>/budget \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"add_usd":5.0}'
  ```
- **Revoke a key immediately (e.g. leaked token or end of test):**
  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/keys/<KEY_ID>/revoke \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```
- **Review and triage incoming tester feedback (submitted via chat or `⚙ → Send feedback…`):**
  ```console
  curl "https://your-gateway.example.workers.dev/admin/feedback?status=new&limit=50" \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```
  Each item includes the tester's label, category, `feature_area`, message, and sanitized feature-specific behavioral tracking (such as recent scout cards, expiry reasons, and trace events when `feature_area` is `scouts`). Mark items `triaged`, `resolved`, or `archived` with `POST /admin/feedback/<FEEDBACK_ID>/status`.
- **Shipping an update (e.g. `v0.1.8`):**
  Have your tester quit **WoW Companion** (**Settings → Quit companion**) and run the new `WoWCompanion-Setup-v0.1.8.exe`. The installer updates `%LOCALAPPDATA%\Programs\WoWCompanion` in place and preserves `%LOCALAPPDATA%\WoWForeverHelper` (encrypted key, privacy masks, text size, and sessions).

---

## 5. Quick Troubleshooting for Testers

- **SmartScreen warning:** Expected on unsigned preview builds; click **More info → Run anyway**.
- **"Budget exceeded" / HTTP 402:** Their capped key hit its USD limit. Observation auto-pauses so it won't keep polling; top up via `/admin/keys/<KEY_ID>/budget` or let them switch to **BYOK** / **Local Subscription CLI** in **Settings → AI access & API key…**.
- **Companion window won't stay over WoW:** Set World of Warcraft display mode to **Windowed** or **Windowed (Fullscreen)** (exclusive fullscreen blocks desktop windows).
- **Live capture says WoW window not found:** Confirm the right WoW edition is selected in **Settings → WoW edition** and that WoW isn't minimized.
- **Addon data not updating:** Run `/reload` in WoW after installing the addon or switching characters; WoW flushes SavedVariables on `/reload` or logout.
- **Privacy reminder when reporting bugs:** Ask testers **never** to share screenshots showing real character/realm names, whispers, BattleTags, or `%LOCALAPPDATA%\WoWForeverHelper\api-credentials.json`. Use **Settings → Session calibration review…** for path-free token/cost stats.
