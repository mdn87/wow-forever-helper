/**
 * WoW Forever Helper — Thin Sponsored Tester & Prepaid-Credits API Gateway (Cloudflare Worker + D1)
 *
 * Security & privacy invariants:
 * - Real upstream keys (ANTHROPIC_API_KEY / OPENAI_API_KEY) live only in Worker secrets.
 * - Tester keys (`wfh_live_...`) are stored only as SHA-256 hashes in D1.
 * - Prompts, screenshots, tool outputs, and AI replies are NEVER logged or stored.
 * - Every tester key enforces a hard USD microdollar cap, RPM limit, model allowlist,
 *   output-token clamp, optional expiry, and instant revocation.
 */

const MAX_BODY_BYTES = 4 * 1024 * 1024;
const MICROS_PER_USD = 1_000_000;
const ALLOWED_TIERS = new Set(["kickoff", "main", "vision", "scout"]);

const DEFAULT_ALLOWED_MODELS = new Set([
  "claude-haiku-5-5",
  "claude-sonnet-5-5",
  "claude-sonnet-5",
  "claude-sonnet-4-6",
  "claude-haiku-4-5-20251001",
  "claude-haiku-4-5",
  "claude-sonnet-4-5",
  "claude-3-5-haiku-latest",
  "claude-3-5-sonnet-latest",
  "gpt-4.1-mini",
  "gpt-4.1-nano",
  "gpt-4.1",
  "gpt-4o-mini",
  "gpt-4o",
  "gemini-2.5-flash",
  "gemini-2.5-pro",
  "anthropic/claude-haiku-5.5",
  "anthropic/claude-sonnet-5.5",
  "anthropic/claude-sonnet-4.6",
  "anthropic/claude-haiku-4.5",
  "anthropic/claude-sonnet-4.5",
]);

// Map retired Anthropic aliases from older companion builds to active models transparently.
const ANTHROPIC_MODEL_ALIASES = {
  "claude-sonnet-4-5": "claude-sonnet-5-5",
  "claude-haiku-4-5": "claude-haiku-5-5",
  "claude-3-5-sonnet-latest": "claude-sonnet-5-5",
  "claude-3-5-haiku-latest": "claude-haiku-5-5",
};

// Per-million-token pricing in USD: [input, output, cache_read, cache_write]
const PRICING_BANDS = [
  ["haiku", [1.0, 5.0, 0.1, 1.25]],
  ["sonnet", [3.0, 15.0, 0.3, 3.75]],
  ["opus", [15.0, 75.0, 1.5, 18.75]],
  ["gpt-4.1-nano", [0.1, 0.4, 0.025, 0.1]],
  ["gpt-4.1-mini", [0.4, 1.6, 0.1, 0.4]],
  ["gpt-4.1", [2.0, 8.0, 0.5, 2.0]],
  ["gpt-4o-mini", [0.15, 0.6, 0.075, 0.15]],
  ["gpt-4o", [2.5, 10.0, 1.25, 2.5]],
  ["gemini-2.5-flash", [0.15, 0.6, 0.04, 0.15]],
  ["gemini-2.5-pro", [1.25, 10.0, 0.31, 1.25]],
  ["flash", [0.15, 0.6, 0.04, 0.15]],
];

function jsonResponse(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

function errorResponse(status, type, message, extraHeaders = {}) {
  return jsonResponse({ error: { type, message } }, status, extraHeaders);
}

function toBase64Url(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i++) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function sha256Hex(text) {
  const data = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function timingSafeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const enc = new TextEncoder();
  const ba = enc.encode(a);
  const bb = enc.encode(b);
  if (ba.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ba.length; i++) {
    diff |= ba[i] ^ bb[i];
  }
  return diff === 0;
}

function extractBearerOrApiKey(request) {
  const xKey = request.headers.get("x-api-key");
  if (xKey && xKey.trim()) return xKey.trim();
  const auth = request.headers.get("authorization") || "";
  if (auth.toLowerCase().startsWith("bearer ")) {
    return auth.slice(7).trim();
  }
  return "";
}

function estimateMicros(model, { inputTokens = 0, cacheReadTokens = 0, cacheWriteTokens = 0, outputTokens = 0, webSearches = 0 }) {
  const low = String(model || "").toLowerCase();
  let rates = [3.0, 15.0, 0.3, 3.75];
  for (const [needle, band] of PRICING_BANDS) {
    if (low.includes(needle)) {
      rates = band;
      break;
    }
  }
  const [inRate, outRate, crRate, cwRate] = rates;
  const usd =
    (Math.max(0, inputTokens) * inRate +
      Math.max(0, cacheReadTokens) * crRate +
      Math.max(0, cacheWriteTokens) * cwRate +
      Math.max(0, outputTokens) * outRate) /
      1_000_000 +
    Math.max(0, webSearches) * 0.01;
  return Math.max(1, Math.round(usd * MICROS_PER_USD));
}

function balanceHeaders(keyRow, turnMicros = null) {
  const budgetUsd = keyRow.budget_usd_micros / MICROS_PER_USD;
  const spentUsd = keyRow.spent_usd_micros / MICROS_PER_USD;
  const remainingUsd = Math.max(0, (keyRow.budget_usd_micros - keyRow.spent_usd_micros) / MICROS_PER_USD);
  const hdrs = {
    "X-WFH-Label": keyRow.label,
    "X-WFH-Budget-USD": budgetUsd.toFixed(6),
    "X-WFH-Spent-USD": spentUsd.toFixed(6),
    "X-WFH-Remaining-USD": remainingUsd.toFixed(6),
  };
  if (turnMicros !== null) {
    hdrs["X-WFH-Turn-Cost-USD"] = (turnMicros / MICROS_PER_USD).toFixed(6);
  }
  return hdrs;
}

function allowedModelsFor(env) {
  const raw = String(env.ALLOWED_MODELS || "").trim();
  if (!raw) return DEFAULT_ALLOWED_MODELS;
  return new Set(
    raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
  );
}

function makeKeyHint(rawKey) {
  if (rawKey.length <= 10) return rawKey.slice(0, 2) + "…" + rawKey.slice(-2);
  return rawKey.slice(0, 4) + "…" + rawKey.slice(-4);
}

function encodeInviteToken(origin, rawKey, protocol, label) {
  const payload = { v: 1, u: origin.replace(/\/+$/g, ""), k: rawKey, p: protocol };
  if (label) payload.l = label;
  const raw = new TextEncoder().encode(JSON.stringify(payload));
  return "wfh1:" + toBase64Url(raw);
}

async function authenticateTesterKey(request, env) {
  const rawKey = extractBearerOrApiKey(request);
  if (!rawKey) {
    return { error: errorResponse(401, "authentication_error", "Missing API key.") };
  }
  const hash = await sha256Hex(rawKey);
  const row = await env.DB.prepare("SELECT * FROM api_keys WHERE key_hash = ? LIMIT 1").bind(hash).first();
  if (!row) {
    return { error: errorResponse(401, "authentication_error", "Invalid API key.") };
  }
  const now = Math.floor(Date.now() / 1000);
  if (row.revoked_at) {
    return { error: errorResponse(403, "key_revoked", "This tester API key has been revoked.") };
  }
  if (row.expires_at && now >= row.expires_at) {
    return { error: errorResponse(403, "key_expired", "This tester API key has expired.") };
  }
  return { keyRow: row, now };
}

function requireAdmin(request, env) {
  const expected = String(env.ADMIN_TOKEN || "");
  if (!expected) {
    return errorResponse(503, "admin_unconfigured", "ADMIN_TOKEN secret is not configured on this Worker.");
  }
  const provided = extractBearerOrApiKey(request);
  if (!provided || !timingSafeEqual(provided, expected)) {
    return errorResponse(401, "authentication_error", "Unauthorized admin request.");
  }
  return null;
}

async function readJsonBody(request) {
  const lenHdr = Number(request.headers.get("content-length") || "0");
  if (Number.isFinite(lenHdr) && lenHdr > MAX_BODY_BYTES) {
    return { error: errorResponse(413, "payload_too_large", "Request exceeds 4 MB limit.") };
  }
  const text = await request.text();
  if (text.length > MAX_BODY_BYTES) {
    return { error: errorResponse(413, "payload_too_large", "Request exceeds 4 MB limit.") };
  }
  try {
    const parsed = JSON.parse(text);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { error: errorResponse(400, "invalid_request", "JSON body must be an object.") };
    }
    return { body: parsed };
  } catch {
    return { error: errorResponse(400, "invalid_request", "Malformed JSON request body.") };
  }
}

async function handleTesterUsage(request, env) {
  const auth = await authenticateTesterKey(request, env);
  if (auth.error) return auth.error;
  const row = auth.keyRow;

  const tierRows = await env.DB.prepare(
    `SELECT tier,
            COUNT(*) AS turns,
            COALESCE(SUM(input_tokens + cache_read_tokens), 0) AS input_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(web_searches), 0) AS web_searches,
            COALESCE(SUM(est_usd_micros), 0) AS spent_micros
       FROM usage_events
      WHERE key_id = ?
      GROUP BY tier`
  )
    .bind(row.id)
    .all();

  const byTier = {};
  for (const item of tierRows.results || []) {
    byTier[item.tier] = {
      turns: Number(item.turns || 0),
      input_tokens: Number(item.input_tokens || 0),
      cache_read_tokens: Number(item.cache_read_tokens || 0),
      cache_write_tokens: Number(item.cache_write_tokens || 0),
      output_tokens: Number(item.output_tokens || 0),
      web_searches: Number(item.web_searches || 0),
      spent_usd: Number(((item.spent_micros || 0) / MICROS_PER_USD).toFixed(6)),
    };
  }

  const budgetUsd = row.budget_usd_micros / MICROS_PER_USD;
  const spentUsd = row.spent_usd_micros / MICROS_PER_USD;
  const remainingUsd = Math.max(0, (row.budget_usd_micros - row.spent_usd_micros) / MICROS_PER_USD);
  return jsonResponse(
    {
      label: row.label,
      budget_usd: Number(budgetUsd.toFixed(6)),
      spent_usd: Number(spentUsd.toFixed(6)),
      remaining_usd: Number(remainingUsd.toFixed(6)),
      expires_at: row.expires_at || null,
      revoked: Boolean(row.revoked_at),
      by_tier: byTier,
    },
    200,
    balanceHeaders(row)
  );
}

async function handleProxyTurn(request, env, protocol) {
  const auth = await authenticateTesterKey(request, env);
  if (auth.error) return auth.error;
  const keyRow = auth.keyRow;
  const now = auth.now;

  // Hard budget cap gate before forwarding.
  if (keyRow.spent_usd_micros >= keyRow.budget_usd_micros) {
    return errorResponse(
      402,
      "budget_exceeded",
      "Tester credit limit reached.",
      balanceHeaders(keyRow)
    );
  }

  // Per-minute rate limit gate via D1.
  const rpmRow = await env.DB.prepare(
    "SELECT COUNT(*) AS cnt FROM usage_events WHERE key_id = ? AND created_at >= ?"
  )
    .bind(keyRow.id, now - 60)
    .first();
  if (Number(rpmRow?.cnt || 0) >= Number(keyRow.rpm_limit || 30)) {
    return errorResponse(429, "rate_limit_exceeded", "Per-minute request limit reached.", balanceHeaders(keyRow));
  }

  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const payload = parsed.body;

  const requestedModel = String(payload.model || "").trim();
  const allowed = allowedModelsFor(env);
  if (!requestedModel || !allowed.has(requestedModel)) {
    return errorResponse(400, "model_not_allowed", "Requested model is not permitted on this tester gateway.");
  }
  const model = (protocol === "anthropic" && ANTHROPIC_MODEL_ALIASES[requestedModel]) || requestedModel;
  payload.model = model;

  // Reject streaming so response usage accounting stays exact and simple.
  if (payload.stream === true) {
    payload.stream = false;
  }

  // Clamp max output tokens to key policy.
  const capTokens = Math.max(64, Math.min(4096, Number(keyRow.max_output_tokens || 2048)));
  if (typeof payload.max_tokens === "number") {
    payload.max_tokens = Math.max(1, Math.min(capTokens, Math.floor(payload.max_tokens)));
  } else {
    payload.max_tokens = capTokens;
  }

  const rawTier = String(request.headers.get("x-wfh-tier") || "main").trim().toLowerCase();
  const tier = ALLOWED_TIERS.has(rawTier) ? rawTier : "main";

  let upstreamUrl;
  let upstreamHeaders;
  if (protocol === "anthropic") {
    const upstreamKey = String(env.ANTHROPIC_API_KEY || "");
    if (!upstreamKey) {
      return errorResponse(503, "upstream_unconfigured", "Anthropic upstream key is not configured.");
    }
    upstreamUrl = "https://api.anthropic.com/v1/messages";
    upstreamHeaders = {
      "Content-Type": "application/json",
      "x-api-key": upstreamKey,
      "anthropic-version": request.headers.get("anthropic-version") || "2023-06-01",
    };
  } else {
    const upstreamKey = String(env.OPENAI_API_KEY || "");
    if (!upstreamKey) {
      return errorResponse(503, "upstream_unconfigured", "OpenAI-compatible upstream key is not configured.");
    }
    const base = String(env.OPENAI_UPSTREAM_BASE || "https://api.openai.com/v1").replace(/\/+$/g, "");
    upstreamUrl = `${base}/chat/completions`;
    upstreamHeaders = {
      "Content-Type": "application/json",
      Authorization: `Bearer ${upstreamKey}`,
    };
  }

  const startedAt = Date.now();
  const upstreamResp = await fetch(upstreamUrl, {
    method: "POST",
    headers: upstreamHeaders,
    body: JSON.stringify(payload),
  });
  const latencyMs = Math.max(0, Date.now() - startedAt);
  const respText = await upstreamResp.text();

  let inputTokens = 0;
  let cacheReadTokens = 0;
  let cacheWriteTokens = 0;
  let outputTokens = 0;
  let webSearches = 0;
  let turnMicros = 0;

  if (upstreamResp.ok) {
    try {
      const respJson = JSON.parse(respText);
      const usage = respJson?.usage || {};
      if (protocol === "anthropic") {
        inputTokens = Number(usage.input_tokens || 0);
        cacheReadTokens = Number(usage.cache_read_input_tokens || 0);
        cacheWriteTokens = Number(usage.cache_creation_input_tokens || 0);
        outputTokens = Number(usage.output_tokens || 0);
        webSearches = Number(usage.server_tool_use?.web_search_requests || 0);
      } else {
        const promptToks = Number(usage.prompt_tokens || 0);
        cacheReadTokens = Number(usage.prompt_tokens_details?.cached_tokens || 0);
        inputTokens = Math.max(0, promptToks - cacheReadTokens);
        outputTokens = Number(usage.completion_tokens || 0);
        if (request.headers.get("x-wfh-web-research") === "1") {
          webSearches = 1;
        }
      }
      turnMicros = estimateMicros(model, {
        inputTokens,
        cacheReadTokens,
        cacheWriteTokens,
        outputTokens,
        webSearches,
      });
    } catch {
      turnMicros = 0;
    }
  }

  // Record metadata-only usage ledger and update tester spend atomically.
  const newSpent = Number(keyRow.spent_usd_micros || 0) + turnMicros;
  await env.DB.batch([
    env.DB.prepare(
      `INSERT INTO usage_events
       (key_id, created_at, tier, protocol, model, input_tokens, cache_read_tokens, cache_write_tokens,
        output_tokens, web_searches, est_usd_micros, status_code, latency_ms)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
    ).bind(
      keyRow.id,
      now,
      tier,
      protocol,
      model,
      inputTokens,
      cacheReadTokens,
      cacheWriteTokens,
      outputTokens,
      webSearches,
      turnMicros,
      upstreamResp.status,
      latencyMs
    ),
    env.DB.prepare(
      "UPDATE api_keys SET spent_usd_micros = spent_usd_micros + ?, last_used_at = ? WHERE id = ?"
    ).bind(turnMicros, now, keyRow.id),
  ]);

  const updatedRow = { ...keyRow, spent_usd_micros: newSpent };
  return new Response(respText, {
    status: upstreamResp.status,
    headers: {
      "Content-Type": upstreamResp.headers.get("content-type") || "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...balanceHeaders(updatedRow, turnMicros),
    },
  });
}

async function handleAdminCreateKey(request, env, url) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;
  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const body = parsed.body;

  const label = String(body.label || "").trim();
  if (!/^[A-Za-z0-9][A-Za-z0-9._ -]{0,47}$/.test(label)) {
    return errorResponse(400, "invalid_request", "Provide a safe label (1-48 chars, e.g. tester-01).");
  }
  const budgetUsd = Number(body.budget_usd ?? 5.0);
  if (!Number.isFinite(budgetUsd) || budgetUsd <= 0 || budgetUsd > 1000) {
    return errorResponse(400, "invalid_request", "budget_usd must be between 0.01 and 1000.");
  }
  const rpmLimit = Math.max(1, Math.min(120, Math.floor(Number(body.rpm_limit ?? 30))));
  const maxOut = Math.max(256, Math.min(4096, Math.floor(Number(body.max_output_tokens ?? 2048))));
  const protocol = body.protocol === "openai" ? "openai" : "anthropic";
  const now = Math.floor(Date.now() / 1000);
  const expiresDays = body.expires_days ? Number(body.expires_days) : null;
  const expiresAt =
    expiresDays && Number.isFinite(expiresDays) && expiresDays > 0
      ? now + Math.floor(expiresDays * 86400)
      : null;

  const rand = new Uint8Array(24);
  crypto.getRandomValues(rand);
  const rawKey = "wfh_live_" + toBase64Url(rand);
  const idBytes = new Uint8Array(8);
  crypto.getRandomValues(idBytes);
  const keyId = "k_" + toBase64Url(idBytes);
  const keyHash = await sha256Hex(rawKey);
  const keyHint = makeKeyHint(rawKey);
  const budgetMicros = Math.round(budgetUsd * MICROS_PER_USD);

  await env.DB.prepare(
    `INSERT INTO api_keys
     (id, key_hash, key_hint, label, budget_usd_micros, spent_usd_micros, rpm_limit, max_output_tokens, created_at, expires_at)
     VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)`
  )
    .bind(keyId, keyHash, keyHint, label, budgetMicros, rpmLimit, maxOut, now, expiresAt)
    .run();

  const inviteToken = encodeInviteToken(url.origin, rawKey, protocol, label);
  return jsonResponse(
    {
      id: keyId,
      label,
      key_hint: keyHint,
      key: rawKey,
      invite_token: inviteToken,
      protocol,
      budget_usd: budgetUsd,
      rpm_limit: rpmLimit,
      expires_at: expiresAt,
      note: "Save or send invite_token now — the raw key is hashed and cannot be retrieved again.",
    },
    201
  );
}

async function handleAdminUsage(request, env) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;

  const keys = await env.DB.prepare(
    "SELECT id, key_hint, label, budget_usd_micros, spent_usd_micros, rpm_limit, created_at, expires_at, revoked_at, last_used_at FROM api_keys ORDER BY created_at DESC"
  ).all();

  const tiers = await env.DB.prepare(
    `SELECT key_id, tier,
            COUNT(*) AS turns,
            COALESCE(SUM(input_tokens + cache_read_tokens), 0) AS input_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(web_searches), 0) AS web_searches,
            COALESCE(SUM(est_usd_micros), 0) AS spent_micros
       FROM usage_events
      GROUP BY key_id, tier`
  ).all();

  const tierMap = {};
  for (const row of tiers.results || []) {
    if (!tierMap[row.key_id]) tierMap[row.key_id] = {};
    tierMap[row.key_id][row.tier] = {
      turns: Number(row.turns || 0),
      input_tokens: Number(row.input_tokens || 0),
      cache_read_tokens: Number(row.cache_read_tokens || 0),
      cache_write_tokens: Number(row.cache_write_tokens || 0),
      output_tokens: Number(row.output_tokens || 0),
      web_searches: Number(row.web_searches || 0),
      spent_usd: Number(((row.spent_micros || 0) / MICROS_PER_USD).toFixed(6)),
    };
  }

  let totalSpentMicros = 0;
  const testers = (keys.results || []).map((k) => {
    totalSpentMicros += Number(k.spent_usd_micros || 0);
    return {
      id: k.id,
      label: k.label,
      key_hint: k.key_hint,
      budget_usd: Number((k.budget_usd_micros / MICROS_PER_USD).toFixed(4)),
      spent_usd: Number((k.spent_usd_micros / MICROS_PER_USD).toFixed(4)),
      remaining_usd: Number(Math.max(0, (k.budget_usd_micros - k.spent_usd_micros) / MICROS_PER_USD).toFixed(4)),
      rpm_limit: k.rpm_limit,
      created_at: k.created_at,
      expires_at: k.expires_at,
      revoked: Boolean(k.revoked_at),
      last_used_at: k.last_used_at,
      by_tier: tierMap[k.id] || {},
    };
  });

  return jsonResponse({
    total_spent_usd: Number((totalSpentMicros / MICROS_PER_USD).toFixed(4)),
    tester_count: testers.length,
    testers,
  });
}

async function handleAdminUpdateBudget(request, env, keyId) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;
  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const body = parsed.body;

  if (typeof body.add_usd === "number" && Number.isFinite(body.add_usd) && body.add_usd > 0) {
    const addMicros = Math.round(body.add_usd * MICROS_PER_USD);
    const res = await env.DB.prepare(
      "UPDATE api_keys SET budget_usd_micros = budget_usd_micros + ? WHERE id = ?"
    )
      .bind(addMicros, keyId)
      .run();
    if (!res.meta?.changes) return errorResponse(404, "not_found", "Key ID not found.");
  } else if (typeof body.budget_usd === "number" && Number.isFinite(body.budget_usd) && body.budget_usd >= 0) {
    const newMicros = Math.round(body.budget_usd * MICROS_PER_USD);
    const res = await env.DB.prepare("UPDATE api_keys SET budget_usd_micros = ? WHERE id = ?")
      .bind(newMicros, keyId)
      .run();
    if (!res.meta?.changes) return errorResponse(404, "not_found", "Key ID not found.");
  } else {
    return errorResponse(400, "invalid_request", "Provide numeric budget_usd or positive add_usd.");
  }
  const updated = await env.DB.prepare(
    "SELECT id, label, budget_usd_micros, spent_usd_micros FROM api_keys WHERE id = ?"
  )
    .bind(keyId)
    .first();
  return jsonResponse({
    id: updated.id,
    label: updated.label,
    budget_usd: Number((updated.budget_usd_micros / MICROS_PER_USD).toFixed(4)),
    spent_usd: Number((updated.spent_usd_micros / MICROS_PER_USD).toFixed(4)),
  });
}

async function handleAdminRevoke(request, env, keyId) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;
  const now = Math.floor(Date.now() / 1000);
  const res = await env.DB.prepare("UPDATE api_keys SET revoked_at = ? WHERE id = ?").bind(now, keyId).run();
  if (!res.meta?.changes) return errorResponse(404, "not_found", "Key ID not found.");
  return jsonResponse({ id: keyId, revoked: true, revoked_at: now });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/g, "") || "/";
    const method = request.method.toUpperCase();

    if (method === "GET" && path === "/health") {
      return jsonResponse({ ok: true, service: "wow-companion-gateway" });
    }
    if (method === "GET" && path === "/v1/usage") {
      return handleTesterUsage(request, env);
    }
    if (method === "POST" && path === "/v1/messages") {
      return handleProxyTurn(request, env, "anthropic");
    }
    if (method === "POST" && path === "/v1/chat/completions") {
      return handleProxyTurn(request, env, "openai");
    }
    if (method === "POST" && path === "/admin/keys") {
      return handleAdminCreateKey(request, env, url);
    }
    if (method === "GET" && path === "/admin/usage") {
      return handleAdminUsage(request, env);
    }
    const budgetMatch = path.match(/^\/admin\/keys\/([A-Za-z0-9_-]+)\/budget$/);
    if (method === "POST" && budgetMatch) {
      return handleAdminUpdateBudget(request, env, budgetMatch[1]);
    }
    const revokeMatch = path.match(/^\/admin\/keys\/([A-Za-z0-9_-]+)\/revoke$/);
    if (method === "POST" && revokeMatch) {
      return handleAdminRevoke(request, env, revokeMatch[1]);
    }
    return errorResponse(404, "not_found", "Endpoint not found.");
  },
};
