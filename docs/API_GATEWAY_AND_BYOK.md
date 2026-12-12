# API Pathway, Sponsored Tester Keys, BYOK, and BYOS

> **Scope:** Active Agentic Companion (`wow_helper/api_keys.py`, `wow_helper/api_client.py`, `wow_helper/api_access_ui.py`, `wow_helper/active_state.py`, `wow_helper/active_engine.py`, `wow_helper/active_window.py`, `gateway/cloudflare-worker/`).
> **Verification status:** Implemented and verified against synthetic offline unit, engine, DPAPI, CLI, and isolated-desktop UI tests. Live deployment to Cloudflare Workers / D1 and live upstream API billing checks against real Anthropic / OpenAI / OpenRouter accounts remain **unverified** until deployed by the operator.

---

## 1. Three Access Modes

Open **Settings → AI access & API key…** inside the Active Companion (available in both Beginner and Advanced modes):

1. **Tester / Sponsored Key (`sponsored`)** — Connects to the operator's thin Cloudflare Worker gateway (OpenAI primary via `/v1/chat/completions` and `/v1/responses`; Anthropic retained as an optional, disabled provider with `ENABLE_ANTHROPIC = "false"` and zero automatic fallback). Your real provider API key stays strictly on the server; each tester gets one revocable, USD-capped key encoded into a single pasteable invite token (`wfh1:...`).
2. **Bring Your Own Key (`byok`)** — Pay-per-token alternative to a monthly AI subscription. Built-in presets cover **OpenAI Direct** (default), **OpenRouter**, **Google Gemini (OpenAI-compat)**, **Custom HTTPS endpoints**, and optional **Anthropic Direct**.
3. **Local Subscription CLI (`byos`)** — Uses an existing signed-in `claude` (Claude Code), `codex` (Codex CLI), or `agy` (Antigravity CLI) session on the machine with zero API billing.

---

## 2. Security & Privacy Boundaries

- **Encrypted local key storage:** On Windows, saved keys are encrypted via `CryptProtectData` (Windows DPAPI, bound to the current Windows user login) under ignored `.runtime/api-credentials.json` (or `%LOCALAPPDATA%\WoWForeverHelper\api-credentials.json` in a packaged bundle). Keys are never written into `active-companion.json`, logs, or calibration traces.
- **Env-var override:** `WFH_API_KEY` overrides the stored key without writing anything to disk.
- **No local paths in API prompts:** In API mode, screenshots are downscaled locally (default max width `1280px` JPEG) and sent inline as base64 image blocks—never via local file paths—and past screenshots are stripped before persisting local multi-turn history (`api_messages.json`).
- **Zero-content AI turn logging & explicit-only feedback:** The Cloudflare Worker D1 schema ([schema.sql](../gateway/cloudflare-worker/schema.sql)) stores **only** SHA-256 key hashes, budget caps, and numeric usage metadata (`tier`, `model`, token counts, web-search count, microdollar estimate, HTTP status, latency) for regular AI turns — regular prompts, screenshots, and replies are never logged or stored. A separate `feedback_submissions` table stores **only** explicit tester feedback deliberately sent via `POST /v1/feedback` (zero AI credit spent, hourly per-key rate cap, plus client- and server-side scrubbing of secrets, paths, emails, BattleTags, and screenshots).
- **Defense against runaway spend:**
  - Server-side atomic pre-request credit reservation (`inflight_reservations` + `reserved_usd_micros` in D1) and atomic in-flight RPM slot gating before forwarding upstream, with post-response reconciliation and stale-reservation expiry — prevents concurrent request bursts from exceeding a key's USD cap or RPM limit (`HTTP 402` / `HTTP 429`).
  - Hard output-token clamp, model allowlist, and zero cross-provider automatic fallback (`ENABLE_ANTHROPIC = "false"` by default).
  - Client-side low-cost, low-latency OpenAI defaults (`gpt-5.4-mini` for Main Chat with default-on web verification; `gpt-4.1-mini` for 30s Vision, Scouts, and delegated `web_lookup` searches via `/v1/responses` with `store: false`; `gpt-6-luna` for Kickoff and Simple Chat `Quick`). Optional Anthropic path retains 4-breakpoint ephemeral prompt caching and Haiku-delegated `web_lookup`.
  - Client-side anti-spam & relog gates: persisted 3-minute AI kickoff cooldown (falls back to zero-token local baseline when triggered repeatedly or across restarts), empty-session reuse and 10-second button cooldown on New Session / New Chat, 45-second relog settle window deferring automatic scouts during rapid character switching, and manual lookup button debounces.
  - Automatic pause of the 30-second Visual Observer on `HTTP 402` / budget cap so capped keys never poll repeatedly.
  - One-click **Apply default WoW chat-box mask** inside the AI Access dialog to black out whispers/guild chat locally before capture upload.

---

## 3. Deploying the Cloudflare Worker Tester Gateway

Files live in `gateway/cloudflare-worker/`. Never commit `wrangler.toml` (it is gitignored).

1. **Create the D1 database and local config:**

   ```console
   cd gateway/cloudflare-worker
   cp wrangler.toml.example wrangler.toml
   npx wrangler d1 create wow-companion-gateway
   ```

   Paste the returned `database_id` into your local gitignored `wrangler.toml`.

2. **Initialize (or migrate) the schema:**

   ```console
   npx wrangler d1 execute wow-companion-gateway --remote --file=./schema.sql
   ```

   If upgrading an existing D1 database that was initialized before tester feedback was added, apply migration `0003`:

   ```console
   npx wrangler d1 execute wow-companion-gateway --remote --file=./migrations/0003_tester_feedback.sql
   ```

3. **Set Worker secrets (never committed to git; prefer `glas run` → `wrangler secret bulk`):**

   ```console
   npx wrangler secret put ADMIN_TOKEN
   npx wrangler secret put OPENAI_API_KEY
   # Optional only if you explicitly set ENABLE_ANTHROPIC = "true":
   npx wrangler secret put ANTHROPIC_API_KEY
   ```

4. **Deploy:**

   ```console
   npx wrangler deploy
   ```

---

## 4. Managing Tester Keys & Tracking Usage

All admin routes require `Authorization: Bearer <ADMIN_TOKEN>`.

- **Mint a capped tester key + one-paste invite token (`\$5.00` cap, 30-day expiry):**

  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/keys \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"label":"tester-01","budget_usd":5.0,"rpm_limit":30,"protocol":"openai","expires_days":30}'
  ```

  Send **only** the returned `invite_token` (`wfh1:...`) privately to your tester. The raw key is hashed immediately and cannot be read back later.

- **Inspect per-tester and per-tier (`kickoff` / `vision` / `scout` / `main`) usage:**

  ```console
  curl https://your-gateway.example.workers.dev/admin/usage \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```

- **Top up a tester's credit (prepaid-credits flow):**

  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/keys/<KEY_ID>/budget \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"add_usd":5.0}'
  ```

- **Revoke a key immediately:**

  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/keys/<KEY_ID>/revoke \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```

- **Review incoming tester feedback (with sanitized feature-aware behavioral tracking):**

  ```console
  curl "https://your-gateway.example.workers.dev/admin/feedback?status=new&limit=50" \
    -H "Authorization: Bearer $ADMIN_TOKEN"
  ```

  Filter optionally by `feature_area=scouts|chat|observer|ui|addon|commands|memory|setup|general`, `category=bug|wrong_info|ux|idea|other`, or `key_id=<KEY_ID>`.

- **Triage / update a feedback item's status (`new`, `triaged`, `resolved`, or `archived`):**

  ```console
  curl -X POST https://your-gateway.example.workers.dev/admin/feedback/<FEEDBACK_ID>/status \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"status":"triaged","operator_note":"Reproduced zone falloff edge case"}'
  ```

---

## 5. Tester Setup Flow

1. Launch the Active Companion (`WoWCompanion-Setup-v0.1.7.exe` per-user Windows installer, portable `WoWCompanion-win64-v0.1.7.zip`, or `python -m wow_helper chat` from source). See [docs/TESTER_HANDOFF_RUNBOOK.md](TESTER_HANDOFF_RUNBOOK.md) for the full operator and first-tester walkthrough.
2. Open **Settings → AI access & API key…**
3. Paste the `wfh1:...` invite token (or a BYOK key such as `sk-ant-...` / `sk-or-...` / `sk-...` / `AIza...`) into the single input box—mode, endpoint, and protocol fill automatically.
4. Click **Apply default WoW chat-box mask**, check the API screenshot privacy confirmation, and click **Save & Activate**.
5. The status bar displays remaining credit (when supported by the gateway or OpenRouter), and **Session calibration review…** (`python -m wow_helper session-review`) breaks down token counts and estimated cost by tier.

### Headless CLI helpers

```console
python -m wow_helper api status
python -m wow_helper api status --check
python -m wow_helper api set-byos --provider claude
python -m wow_helper api clear-key
python -m wow_helper feedback list
python -m wow_helper feedback submit "Scouts stayed after changing zones" --area scouts
python -m wow_helper feedback export
```
