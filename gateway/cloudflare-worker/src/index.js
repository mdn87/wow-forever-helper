/**
 * WoW Forever Helper — Thin Sponsored Tester & Prepaid-Credits API Gateway (Cloudflare Worker + D1)
 *
 * Security & privacy invariants:
 * - Primary upstream is OpenAI (`/v1/chat/completions` and `/v1/responses`).
 * - Anthropic (`/v1/messages`) is retained as an optional, disabled provider (`ENABLE_ANTHROPIC = "false"`).
 *   There is ZERO automatic fallback between providers.
 * - Real upstream keys (`OPENAI_API_KEY`, optional `ANTHROPIC_API_KEY`) live only in Worker secrets.
 * - Tester keys (`wfh_live_...`) are stored only as SHA-256 hashes in D1.
 * - Prompts, screenshots, tool outputs, and AI replies are NEVER logged or stored (`store: false` on Responses API).
 * - Every tester key enforces atomic pre-request credit reservation and RPM slot gating in D1 before
 *   forwarding upstream, plus post-response reconciliation so concurrent bursts cannot exceed budget or RPM caps.
 */

const MAX_BODY_BYTES = 4 * 1024 * 1024;
const MICROS_PER_USD = 1_000_000;
const RESERVATION_TTL_SEC = 180;
const ALLOWED_TIERS = new Set(["kickoff", "main", "vision", "scout"]);
const FEEDBACK_CATEGORIES = new Set(["bug", "wrong_info", "ux", "idea", "other"]);
const FEEDBACK_FEATURE_AREAS = new Set([
  "scouts",
  "chat",
  "observer",
  "ui",
  "addon",
  "commands",
  "memory",
  "setup",
  "general",
]);
const FEEDBACK_SOURCES = new Set(["dialog", "chat_command", "chat_agent", "cli"]);
const FEEDBACK_STATUSES = new Set(["new", "triaged", "resolved", "archived"]);
const MAX_FEEDBACK_MESSAGE_CHARS = 4000;
const MAX_FEEDBACK_BEHAVIORAL_BYTES = 16_384;
const MAX_FEEDBACK_PER_HOUR = 12;

const DEFAULT_OPENAI_MODELS = new Set([
  "gpt-4.1-mini",
  "gpt-6-luna",
  "gpt-6.1-terra",
  "gpt-5.4-mini",
  "gpt-5.4-nano",
  "gpt-5.4",
  "gpt-4.1-nano",
  "gpt-5-mini",
  "gpt-5-nano",
  "gpt-5",
  "gpt-4.1",
  "gpt-4o-mini",
  "gpt-4o",
  "openai/gpt-4.1-mini",
  "openai/gpt-5.4-mini",
  "openai/gpt-5.4-nano",
  "openai/gpt-5.4",
  "openai/gpt-6-luna",
  "openai/gpt-6.1-terra",
  "openai/gpt-4.1",
  "gemini-2.5-flash",
  "gemini-2.5-pro",
]);

const OPENAI_MODEL_ALIASES = {
  "gpt-4.1-nano": "gpt-6-luna",
};

const DEFAULT_ANTHROPIC_MODELS = new Set([
  "claude-haiku-5-5",
  "claude-sonnet-5-5",
  "claude-sonnet-5",
  "claude-sonnet-4-6",
  "claude-haiku-4-5-20251001",
  "claude-haiku-4-5",
  "claude-sonnet-4-5",
  "claude-3-5-haiku-latest",
  "claude-3-5-sonnet-latest",
]);

// Map retired Anthropic aliases from older companion builds only when Anthropic is explicitly enabled.
const ANTHROPIC_MODEL_ALIASES = {
  "claude-sonnet-4-5": "claude-sonnet-5-5",
  "claude-haiku-4-5": "claude-haiku-5-5",
  "claude-3-5-sonnet-latest": "claude-sonnet-5-5",
  "claude-3-5-haiku-latest": "claude-haiku-5-5",
};

// Per-million-token pricing in USD: [input, output, cache_read, cache_write]
// Ordered most-specific first so substring matching picks the exact tier.
const PRICING_BANDS = [
  ["gpt-6-luna", [0.1, 0.5, 0.01, 0.1]],
  ["gpt-6.1-terra", [1.0, 5.0, 0.1, 1.0]],
  ["gpt-5.4-nano", [0.2, 1.25, 0.02, 0.2]],
  ["gpt-5.4-mini", [0.75, 4.5, 0.08, 0.75]],
  ["gpt-5.4", [2.5, 15.0, 0.25, 2.5]],
  ["gpt-5-nano", [0.05, 0.4, 0.005, 0.05]],
  ["gpt-5-mini", [0.25, 2.0, 0.025, 0.25]],
  ["gpt-5", [1.25, 10.0, 0.125, 1.25]],
  ["gpt-4.1-nano", [0.1, 0.4, 0.025, 0.1]],
  ["gpt-4.1-mini", [0.4, 1.6, 0.1, 0.4]],
  ["gpt-4.1", [2.0, 8.0, 0.5, 2.0]],
  ["gpt-4o-mini", [0.15, 0.6, 0.075, 0.15]],
  ["gpt-4o", [2.5, 10.0, 1.25, 2.5]],
  ["gemini-2.5-flash", [0.15, 0.6, 0.04, 0.15]],
  ["gemini-2.5-pro", [1.25, 10.0, 0.31, 1.25]],
  ["flash", [0.15, 0.6, 0.04, 0.15]],
  ["haiku", [1.0, 5.0, 0.1, 1.25]],
  ["sonnet", [3.0, 15.0, 0.3, 3.75]],
  ["opus", [15.0, 75.0, 1.5, 18.75]],
];

function isAnthropicEnabled(env) {
  return String(env?.ENABLE_ANTHROPIC || "").trim().toLowerCase() === "true";
}

function usesMaxCompletionTokens(model) {
  const low = String(model || "").toLowerCase();
  const base = low.includes("/") ? low.split("/").pop() : low;
  return (
    base.startsWith("gpt-5") ||
    base.startsWith("gpt-6") ||
    base.startsWith("o1") ||
    base.startsWith("o3") ||
    base.startsWith("o4")
  );
}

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

function pricingRatesFor(model) {
  const low = String(model || "").toLowerCase();
  for (const [needle, band] of PRICING_BANDS) {
    if (low.includes(needle)) {
      return band;
    }
  }
  // Conservative fallback if an unrecognized model is explicitly allowlisted.
  return [2.0, 8.0, 0.5, 2.0];
}

function estimateMicros(model, { inputTokens = 0, cacheReadTokens = 0, cacheWriteTokens = 0, outputTokens = 0, webSearches = 0 }) {
  const [inRate, outRate, crRate, cwRate] = pricingRatesFor(model);
  const usd =
    (Math.max(0, inputTokens) * inRate +
      Math.max(0, cacheReadTokens) * crRate +
      Math.max(0, cacheWriteTokens) * cwRate +
      Math.max(0, outputTokens) * outRate) /
      1_000_000 +
    Math.max(0, webSearches) * 0.01;
  return Math.max(1, Math.round(usd * MICROS_PER_USD));
}

function countImageBlocks(payload) {
  let count = 0;
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      for (const item of node) walk(item);
      return;
    }
    const t = node.type;
    if (t === "image_url" || t === "image" || t === "input_image") {
      count += 1;
      return;
    }
    for (const val of Object.values(node)) {
      if (val && typeof val === "object") walk(val);
    }
  };
  walk(payload.messages);
  walk(payload.input);
  return count;
}

function estimateWebSearchCeiling(payload, request, protocol) {
  const tools = Array.isArray(payload.tools) ? payload.tools : [];
  for (const tool of tools) {
    if (!tool || typeof tool !== "object") continue;
    const t = String(tool.type || "").toLowerCase();
    if (t === "web_search" || t.startsWith("web_search_")) {
      const maxUses = Number(tool.max_uses);
      return Number.isFinite(maxUses) && maxUses > 0 ? Math.min(3, Math.floor(maxUses)) : 1;
    }
  }
  if (Array.isArray(payload.plugins) && payload.plugins.some((p) => p?.id === "web")) {
    return 1;
  }
  if (protocol !== "openai_responses" && request.headers.get("x-wfh-web-research") === "1" && Array.isArray(payload.plugins)) {
    return 1;
  }
  return 0;
}

function computeReservationAndTokenLimit({ model, rawBytes, payload, capTokens, availableMicros, request, protocol }) {
  const imageCount = countImageBlocks(payload);
  // Strip base64 payload bytes from text-token approximation so images aren't double-counted.
  const approxTextChars = Math.max(0, rawBytes - imageCount * 60_000);
  const estInputTokens = Math.max(64, Math.ceil(approxTextChars / 3)) + imageCount * 1500;
  const estWebSearches = estimateWebSearchCeiling(payload, request, protocol);

  const requestedOut =
    protocol === "openai_responses"
      ? payload.max_output_tokens
      : (payload.max_completion_tokens ?? payload.max_tokens);
  let effectiveOut =
    typeof requestedOut === "number" && Number.isFinite(requestedOut)
      ? Math.max(1, Math.min(capTokens, Math.floor(requestedOut)))
      : capTokens;

  const minFloorMicros = estimateMicros(model, {
    inputTokens: estInputTokens,
    outputTokens: Math.min(64, effectiveOut),
    webSearches: estWebSearches,
  });
  if (availableMicros < minFloorMicros) {
    return { allowed: false, reserveMicros: minFloorMicros, effectiveOut };
  }

  const worstCaseMicros = estimateMicros(model, {
    inputTokens: estInputTokens,
    outputTokens: effectiveOut,
    webSearches: estWebSearches,
  });
  if (worstCaseMicros <= availableMicros) {
    return { allowed: true, reserveMicros: worstCaseMicros, effectiveOut };
  }

  // Remaining budget covers input + minimum response, so tighten max output tokens to fit remaining balance
  // and reserve ALL remaining credit to block concurrent requests from overspending.
  const [, outRate] = pricingRatesFor(model);
  const inputAndSearchMicros = estimateMicros(model, {
    inputTokens: estInputTokens,
    outputTokens: 0,
    webSearches: estWebSearches,
  });
  const microsForOutput = Math.max(0, availableMicros - inputAndSearchMicros);
  const affordableOut = outRate > 0 ? Math.floor((microsForOutput / MICROS_PER_USD) / (outRate / 1_000_000)) : effectiveOut;
  effectiveOut = Math.max(Math.min(64, effectiveOut), Math.min(effectiveOut, affordableOut));
  return { allowed: true, reserveMicros: availableMicros, effectiveOut };
}

function balanceHeaders(keyRow, turnMicros = null) {
  const budgetUsd = keyRow.budget_usd_micros / MICROS_PER_USD;
  const spentUsd = keyRow.spent_usd_micros / MICROS_PER_USD;
  const reservedMicros = Number(keyRow.reserved_usd_micros || 0);
  const remainingUsd = Math.max(
    0,
    (keyRow.budget_usd_micros - keyRow.spent_usd_micros - reservedMicros) / MICROS_PER_USD
  );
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

function allowedModelsFor(env, protocol) {
  const raw = String(env.ALLOWED_MODELS || "").trim();
  if (raw) {
    return new Set(
      raw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
    );
  }
  if (protocol === "anthropic") {
    return isAnthropicEnabled(env) ? DEFAULT_ANTHROPIC_MODELS : new Set();
  }
  return DEFAULT_OPENAI_MODELS;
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
    return { body: parsed, rawBytes: text.length };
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
  const reservedUsd = Number(row.reserved_usd_micros || 0) / MICROS_PER_USD;
  const remainingUsd = Math.max(0, (row.budget_usd_micros - row.spent_usd_micros - Number(row.reserved_usd_micros || 0)) / MICROS_PER_USD);
  return jsonResponse(
    {
      label: row.label,
      budget_usd: Number(budgetUsd.toFixed(6)),
      spent_usd: Number(spentUsd.toFixed(6)),
      reserved_usd: Number(reservedUsd.toFixed(6)),
      remaining_usd: Number(remainingUsd.toFixed(6)),
      expires_at: row.expires_at || null,
      revoked: Boolean(row.revoked_at),
      by_tier: byTier,
    },
    200,
    balanceHeaders(row)
  );
}

async function reserveCreditAndRpmSlot(env, keyId, reserveMicros, now) {
  const rand = new Uint8Array(12);
  crypto.getRandomValues(rand);
  const reservationId = "res_" + toBase64Url(rand);
  const expiresAt = now + RESERVATION_TTL_SEC;

  const batchRes = await env.DB.batch([
    env.DB.prepare("DELETE FROM inflight_reservations WHERE key_id = ? AND expires_at <= ?").bind(keyId, now),
    env.DB.prepare(
      `INSERT INTO inflight_reservations (id, key_id, reserved_micros, created_at, expires_at)
       SELECT ?, id, ?, ?, ?
         FROM api_keys
        WHERE id = ?
          AND revoked_at IS NULL
          AND (expires_at IS NULL OR expires_at > ?)
          AND (
            spent_usd_micros
            + COALESCE((SELECT SUM(reserved_micros) FROM inflight_reservations WHERE key_id = ? AND expires_at > ?), 0)
            + ?
          ) <= budget_usd_micros
          AND (
            (SELECT COUNT(*) FROM usage_events WHERE key_id = ? AND created_at >= ?)
            + (SELECT COUNT(*) FROM inflight_reservations WHERE key_id = ? AND expires_at > ?)
          ) < rpm_limit`
    ).bind(
      reservationId,
      reserveMicros,
      now,
      expiresAt,
      keyId,
      now,
      keyId,
      now,
      reserveMicros,
      keyId,
      now - 60,
      keyId,
      now
    ),
    env.DB.prepare(
      `UPDATE api_keys
          SET reserved_usd_micros = COALESCE(
            (SELECT SUM(reserved_micros) FROM inflight_reservations WHERE key_id = ? AND expires_at > ?),
            0
          )
        WHERE id = ?`
    ).bind(keyId, now, keyId),
  ]);

  const inserted = Number(batchRes?.[1]?.meta?.changes || 0) === 1;
  return { inserted, reservationId };
}

async function diagnoseRejection(env, keyId, now) {
  const [freshKey, recentRow, inflightRow] = await Promise.all([
    env.DB.prepare("SELECT * FROM api_keys WHERE id = ? LIMIT 1").bind(keyId).first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM usage_events WHERE key_id = ? AND created_at >= ?")
      .bind(keyId, now - 60)
      .first(),
    env.DB.prepare("SELECT COUNT(*) AS cnt FROM inflight_reservations WHERE key_id = ? AND expires_at > ?")
      .bind(keyId, now)
      .first(),
  ]);
  if (!freshKey) {
    return errorResponse(401, "authentication_error", "Invalid API key.");
  }
  if (freshKey.revoked_at) {
    return errorResponse(403, "key_revoked", "This tester API key has been revoked.");
  }
  if (freshKey.expires_at && now >= freshKey.expires_at) {
    return errorResponse(403, "key_expired", "This tester API key has expired.");
  }
  const activeCount = Number(recentRow?.cnt || 0) + Number(inflightRow?.cnt || 0);
  if (activeCount >= Number(freshKey.rpm_limit || 30)) {
    return errorResponse(429, "rate_limit_exceeded", "Per-minute request limit reached.", balanceHeaders(freshKey));
  }
  return errorResponse(402, "budget_exceeded", "Tester credit limit reached.", balanceHeaders(freshKey));
}

async function handleProxyTurn(request, env, protocol) {
  if (protocol === "anthropic" && !isAnthropicEnabled(env)) {
    return errorResponse(
      403,
      "provider_disabled",
      "Anthropic inference is disabled on this gateway. Use the OpenAI protocol endpoint."
    );
  }

  const auth = await authenticateTesterKey(request, env);
  if (auth.error) return auth.error;
  const keyRow = auth.keyRow;
  const now = auth.now;

  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const payload = parsed.body;
  const rawBytes = parsed.rawBytes;

  const requestedModel = String(payload.model || "").trim();
  const allowed = allowedModelsFor(env, protocol);
  if (!requestedModel || !allowed.has(requestedModel)) {
    return errorResponse(400, "model_not_allowed", "Requested model is not permitted on this tester gateway.");
  }
  const model =
    (protocol === "anthropic"
      ? ANTHROPIC_MODEL_ALIASES[requestedModel]
      : OPENAI_MODEL_ALIASES[requestedModel]) || requestedModel;
  payload.model = model;

  // Reject streaming so response usage accounting stays exact and simple.
  if (payload.stream === true) {
    payload.stream = false;
  }
  if (protocol === "openai_responses") {
    // Enforce zero server-side storage on OpenAI Responses API.
    payload.store = false;
  }

  const capTokens = Math.max(64, Math.min(4096, Number(keyRow.max_output_tokens || 2048)));
  const rawTier = String(request.headers.get("x-wfh-tier") || "main").trim().toLowerCase();
  const tier = ALLOWED_TIERS.has(rawTier) ? rawTier : "main";

  // Resolve upstream credentials BEFORE reserving credit (zero automatic cross-provider fallback!).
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
      return errorResponse(503, "upstream_unconfigured", "OpenAI upstream key is not configured.");
    }
    const base = String(env.OPENAI_UPSTREAM_BASE || "https://api.openai.com/v1").replace(/\/+$/g, "");
    upstreamUrl = protocol === "openai_responses" ? `${base}/responses` : `${base}/chat/completions`;
    upstreamHeaders = {
      "Content-Type": "application/json",
      Authorization: `Bearer ${upstreamKey}`,
    };
    const orgId = String(env.OPENAI_ORG_ID || "").trim();
    if (orgId) {
      upstreamHeaders["OpenAI-Organization"] = orgId;
    }
  }

  // First purge stale reservations cleanly and compute live available credit before reservation.
  const activeResRow = await env.DB.prepare(
    "SELECT COALESCE(SUM(reserved_micros), 0) AS total_reserved FROM inflight_reservations WHERE key_id = ? AND expires_at > ?"
  )
    .bind(keyRow.id, now)
    .first();
  const liveReserved = Number(activeResRow?.total_reserved || 0);
  const availableMicros = Math.max(0, Number(keyRow.budget_usd_micros || 0) - Number(keyRow.spent_usd_micros || 0) - liveReserved);
  if (availableMicros <= 0) {
    return errorResponse(
      402,
      "budget_exceeded",
      "Tester credit limit reached.",
      balanceHeaders({ ...keyRow, reserved_usd_micros: liveReserved })
    );
  }

  const plan = computeReservationAndTokenLimit({
    model,
    rawBytes,
    payload,
    capTokens,
    availableMicros,
    request,
    protocol,
  });
  if (!plan.allowed) {
    return errorResponse(
      402,
      "budget_exceeded",
      "Tester credit limit reached.",
      balanceHeaders({ ...keyRow, reserved_usd_micros: liveReserved })
    );
  }

  // Apply the clamped output-token budget to the outgoing payload.
  if (protocol === "openai_responses") {
    payload.max_output_tokens = plan.effectiveOut;
  } else if (protocol === "openai" && usesMaxCompletionTokens(model)) {
    delete payload.max_tokens;
    payload.max_completion_tokens = plan.effectiveOut;
  } else {
    payload.max_tokens = plan.effectiveOut;
  }

  // Atomically reserve credit and an in-flight RPM slot in D1 BEFORE forwarding upstream (PR #51 P1).
  const reservation = await reserveCreditAndRpmSlot(env, keyRow.id, plan.reserveMicros, now);
  if (!reservation.inserted) {
    return diagnoseRejection(env, keyRow.id, now);
  }

  const startedAt = Date.now();
  let upstreamResp = null;
  let respText = "";
  let inputTokens = 0;
  let cacheReadTokens = 0;
  let cacheWriteTokens = 0;
  let outputTokens = 0;
  let webSearches = 0;
  let turnMicros = 0;
  let reconciled = false;

  try {
    upstreamResp = await fetch(upstreamUrl, {
      method: "POST",
      headers: upstreamHeaders,
      body: JSON.stringify(payload),
    });
    const latencyMs = Math.max(0, Date.now() - startedAt);
    respText = await upstreamResp.text();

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
        } else if (protocol === "openai_responses") {
          const totalIn = Number(usage.input_tokens || 0);
          cacheReadTokens = Number(usage.input_tokens_details?.cached_tokens || 0);
          inputTokens = Math.max(0, totalIn - cacheReadTokens);
          outputTokens = Number(usage.output_tokens || 0);
          const outItems = Array.isArray(respJson?.output) ? respJson.output : [];
          webSearches = outItems.filter((item) => item && item.type === "web_search_call").length;
        } else {
          const promptToks = Number(usage.prompt_tokens || 0);
          cacheReadTokens = Number(usage.prompt_tokens_details?.cached_tokens || 0);
          inputTokens = Math.max(0, promptToks - cacheReadTokens);
          outputTokens = Number(usage.completion_tokens || 0);
          if (Array.isArray(payload.plugins) && payload.plugins.some((p) => p?.id === "web")) {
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

    const doneAt = Math.floor(Date.now() / 1000);
    await env.DB.batch([
      env.DB.prepare("DELETE FROM inflight_reservations WHERE id = ?").bind(reservation.reservationId),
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
        `UPDATE api_keys
            SET spent_usd_micros = spent_usd_micros + ?,
                reserved_usd_micros = COALESCE(
                  (SELECT SUM(reserved_micros) FROM inflight_reservations WHERE key_id = ? AND expires_at > ?),
                  0
                ),
                last_used_at = ?
          WHERE id = ?`
      ).bind(turnMicros, keyRow.id, doneAt, doneAt, keyRow.id),
    ]);
    reconciled = true;

    const latestKey =
      (await env.DB.prepare("SELECT * FROM api_keys WHERE id = ? LIMIT 1").bind(keyRow.id).first()) || {
        ...keyRow,
        spent_usd_micros: Number(keyRow.spent_usd_micros || 0) + turnMicros,
        reserved_usd_micros: 0,
      };
    return new Response(respText, {
      status: upstreamResp.status,
      headers: {
        "Content-Type": upstreamResp.headers.get("content-type") || "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        ...balanceHeaders(latestKey, turnMicros),
      },
    });
  } finally {
    if (!reconciled) {
      const doneAt = Math.floor(Date.now() / 1000);
      await env.DB.batch([
        env.DB.prepare("DELETE FROM inflight_reservations WHERE id = ?").bind(reservation.reservationId),
        env.DB.prepare(
          `UPDATE api_keys
              SET reserved_usd_micros = COALESCE(
                (SELECT SUM(reserved_micros) FROM inflight_reservations WHERE key_id = ? AND expires_at > ?),
                0
              )
            WHERE id = ?`
        ).bind(keyRow.id, doneAt, keyRow.id),
      ]);
    }
  }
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
  const rawProto = body.protocol ? String(body.protocol).trim().toLowerCase() : "openai";
  if (rawProto !== "openai" && rawProto !== "anthropic") {
    return errorResponse(400, "invalid_request", "protocol must be 'openai' or 'anthropic'.");
  }
  if (rawProto === "anthropic" && !isAnthropicEnabled(env)) {
    return errorResponse(
      400,
      "provider_disabled",
      "Anthropic inference is disabled on this gateway. Mint an 'openai' key or explicitly enable ENABLE_ANTHROPIC."
    );
  }
  const protocol = rawProto;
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
     (id, key_hash, key_hint, label, budget_usd_micros, spent_usd_micros, reserved_usd_micros, rpm_limit, max_output_tokens, created_at, expires_at)
     VALUES (?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)`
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
    "SELECT id, key_hint, label, budget_usd_micros, spent_usd_micros, reserved_usd_micros, rpm_limit, created_at, expires_at, revoked_at, last_used_at FROM api_keys ORDER BY created_at DESC"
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
    const reserved = Number(k.reserved_usd_micros || 0);
    return {
      id: k.id,
      label: k.label,
      key_hint: k.key_hint,
      budget_usd: Number((k.budget_usd_micros / MICROS_PER_USD).toFixed(4)),
      spent_usd: Number((k.spent_usd_micros / MICROS_PER_USD).toFixed(4)),
      reserved_usd: Number((reserved / MICROS_PER_USD).toFixed(4)),
      remaining_usd: Number(Math.max(0, (k.budget_usd_micros - k.spent_usd_micros - reserved) / MICROS_PER_USD).toFixed(4)),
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
    "SELECT id, label, budget_usd_micros, spent_usd_micros, reserved_usd_micros FROM api_keys WHERE id = ?"
  )
    .bind(keyId)
    .first();
  return jsonResponse({
    id: updated.id,
    label: updated.label,
    budget_usd: Number((updated.budget_usd_micros / MICROS_PER_USD).toFixed(4)),
    spent_usd: Number((updated.spent_usd_micros / MICROS_PER_USD).toFixed(4)),
    reserved_usd: Number((Number(updated.reserved_usd_micros || 0) / MICROS_PER_USD).toFixed(4)),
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

function scrubFeedbackString(text, maxLen = 4000) {
  let out = String(text ?? "").replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, "").trim();
  if (!out) return "";
  out = out
    .replace(/wfh1:[A-Za-z0-9_-]{8,}/g, "[redacted]")
    .replace(/wfh_(?:live|test)_[A-Za-z0-9_-]{8,}/g, "[redacted]")
    .replace(/sk-ant-[A-Za-z0-9_-]{8,}/g, "[redacted]")
    .replace(/sk-or-v1-[A-Za-z0-9_-]{8,}/g, "[redacted]")
    .replace(/sk-[A-Za-z0-9_-]{12,}/g, "[redacted]")
    .replace(/AIza[A-Za-z0-9_-]{16,}/g, "[redacted]")
    .replace(/(authorization\s*[:=]\s*bearer\s+)[^\s"',;]+/gi, "$1[redacted]")
    .replace(/(x-api-key\s*[:=]\s*)[^\s"',;]+/gi, "$1[redacted]")
    .replace(/[A-Za-z]:[\\/]+Users[\\/]+[^\s"',;)\]}]+/gi, "[path]")
    .replace(/(?:\/c\/Users|\/home|\/Users)\/[^\s"',;)\]}]+/gi, "[path]")
    .replace(/WTF[\\/]+Account[\\/]+\d+/gi, "WTF/Account/[redacted]")
    .replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, "[email]")
    .replace(/\b[A-Za-z][A-Za-z0-9]{2,11}#[0-9]{4,5}\b/g, "[battletag]");
  return out.slice(0, maxLen).trim();
}

function scrubFeedbackValue(value, depth = 0) {
  if (depth > 6) return null;
  if (value === null || typeof value === "boolean") return value;
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string") return scrubFeedbackString(value, 600);
  if (Array.isArray(value)) {
    return value.slice(0, 40).map((item) => scrubFeedbackValue(item, depth + 1));
  }
  if (typeof value === "object") {
    const clean = {};
    let count = 0;
    for (const [k, v] of Object.entries(value)) {
      if (count >= 50) break;
      const key = String(k || "").trim().slice(0, 64);
      if (!key) continue;
      clean[key] = scrubFeedbackValue(v, depth + 1);
      count += 1;
    }
    return clean;
  }
  return null;
}

async function handleSubmitFeedback(request, env) {
  const auth = await authenticateTesterKey(request, env);
  if (auth.error) return auth.error;
  const keyRow = auth.keyRow;
  const now = auth.now;

  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const body = parsed.body;

  const message = scrubFeedbackString(body.message, MAX_FEEDBACK_MESSAGE_CHARS);
  if (!message) {
    return errorResponse(400, "invalid_request", "Feedback message is required.");
  }

  const rawCategory = String(body.category || "other").trim().toLowerCase();
  const category = FEEDBACK_CATEGORIES.has(rawCategory) ? rawCategory : "other";

  const rawArea = String(body.feature_area || "general").trim().toLowerCase();
  const featureArea = FEEDBACK_FEATURE_AREAS.has(rawArea) ? rawArea : "general";

  const rawSource = String(body.source || "dialog").trim().toLowerCase();
  const source = FEEDBACK_SOURCES.has(rawSource) ? rawSource : "dialog";

  const appVersion = scrubFeedbackString(body.app_version || "", 32);
  const uiMode = scrubFeedbackString(body.ui_mode || "", 32);
  const edition = scrubFeedbackString(body.edition || "", 48);

  let behavioralObj = {};
  if (body.behavioral && typeof body.behavioral === "object" && !Array.isArray(body.behavioral)) {
    behavioralObj = scrubFeedbackValue(body.behavioral, 0) || {};
  }
  let behavioralJson = JSON.stringify(behavioralObj);
  if (behavioralJson.length > MAX_FEEDBACK_BEHAVIORAL_BYTES) {
    behavioralJson = JSON.stringify({
      truncated: true,
      environment: behavioralObj.environment || {},
      feature_area: featureArea,
    });
  }

  const idBytes = new Uint8Array(9);
  crypto.getRandomValues(idBytes);
  const feedbackId = "fb_" + toBase64Url(idBytes);

  const insertRes = await env.DB.prepare(
    `INSERT INTO feedback_submissions
     (id, key_id, created_at, source, category, feature_area, message, app_version, ui_mode, edition, behavioral_json, status, operator_note, updated_at)
     SELECT ?, id, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', '', NULL
       FROM api_keys
      WHERE id = ?
        AND revoked_at IS NULL
        AND (expires_at IS NULL OR expires_at > ?)
        AND (SELECT COUNT(*) FROM feedback_submissions WHERE key_id = ? AND created_at >= ?) < ?`
  )
    .bind(
      feedbackId,
      now,
      source,
      category,
      featureArea,
      message,
      appVersion,
      uiMode,
      edition,
      behavioralJson,
      keyRow.id,
      now,
      keyRow.id,
      now - 3600,
      MAX_FEEDBACK_PER_HOUR
    )
    .run();

  if (Number(insertRes?.meta?.changes || 0) !== 1) {
    return errorResponse(
      429,
      "feedback_rate_limited",
      "Hourly tester feedback limit reached. Your note is saved locally — try again later."
    );
  }

  return jsonResponse(
    {
      ok: true,
      id: feedbackId,
      created_at: now,
      status: "new",
      label: keyRow.label,
      category,
      feature_area: featureArea,
      source,
    },
    201,
    balanceHeaders(keyRow)
  );
}

async function handleAdminListFeedback(request, env, url) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;

  const rawStatus = String(url.searchParams.get("status") || "").trim().toLowerCase();
  const keyId = String(url.searchParams.get("key_id") || "").trim();
  const rawArea = String(url.searchParams.get("feature_area") || "").trim().toLowerCase();
  const rawCategory = String(url.searchParams.get("category") || "").trim().toLowerCase();
  const rawLimit = Number(url.searchParams.get("limit") || 50);
  const limit = Number.isFinite(rawLimit) ? Math.max(1, Math.min(200, Math.floor(rawLimit))) : 50;

  const clauses = [];
  const binds = [];
  if (rawStatus && rawStatus !== "all") {
    if (!FEEDBACK_STATUSES.has(rawStatus)) {
      return errorResponse(400, "invalid_request", "status must be new, triaged, resolved, archived, or all.");
    }
    clauses.push("f.status = ?");
    binds.push(rawStatus);
  }
  if (keyId) {
    clauses.push("f.key_id = ?");
    binds.push(keyId);
  }
  if (rawArea) {
    if (!FEEDBACK_FEATURE_AREAS.has(rawArea)) {
      return errorResponse(400, "invalid_request", "Unknown feature_area filter.");
    }
    clauses.push("f.feature_area = ?");
    binds.push(rawArea);
  }
  if (rawCategory) {
    if (!FEEDBACK_CATEGORIES.has(rawCategory)) {
      return errorResponse(400, "invalid_request", "Unknown category filter.");
    }
    clauses.push("f.category = ?");
    binds.push(rawCategory);
  }

  const whereSql = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
  const sql = `
    SELECT f.id, f.key_id, k.label AS tester_label, k.key_hint AS key_hint,
           f.created_at, f.source, f.category, f.feature_area, f.message,
           f.app_version, f.ui_mode, f.edition, f.behavioral_json,
           f.status, f.operator_note, f.updated_at
      FROM feedback_submissions f
      LEFT JOIN api_keys k ON k.id = f.key_id
      ${whereSql}
     ORDER BY f.created_at DESC
     LIMIT ?`;
  binds.push(limit);

  const rows = await env.DB.prepare(sql).bind(...binds).all();
  const items = (rows.results || []).map((row) => {
    let behavioral = {};
    try {
      const parsed = JSON.parse(String(row.behavioral_json || "{}"));
      if (parsed && typeof parsed === "object") behavioral = parsed;
    } catch {
      behavioral = {};
    }
    return {
      id: row.id,
      key_id: row.key_id,
      tester_label: row.tester_label || "",
      key_hint: row.key_hint || "",
      created_at: row.created_at,
      source: row.source,
      category: row.category,
      feature_area: row.feature_area,
      message: row.message,
      app_version: row.app_version || "",
      ui_mode: row.ui_mode || "",
      edition: row.edition || "",
      behavioral,
      status: row.status,
      operator_note: row.operator_note || "",
      updated_at: row.updated_at || null,
    };
  });

  return jsonResponse({ count: items.length, items });
}

async function handleAdminUpdateFeedbackStatus(request, env, feedbackId) {
  const denied = requireAdmin(request, env);
  if (denied) return denied;
  const parsed = await readJsonBody(request);
  if (parsed.error) return parsed.error;
  const body = parsed.body;

  const status = String(body.status || "").trim().toLowerCase();
  if (!FEEDBACK_STATUSES.has(status)) {
    return errorResponse(400, "invalid_request", "status must be one of: new, triaged, resolved, archived.");
  }
  const hasNote = Object.prototype.hasOwnProperty.call(body, "operator_note");
  const note = hasNote ? scrubFeedbackString(body.operator_note || "", 1000) : null;
  const now = Math.floor(Date.now() / 1000);

  let res;
  if (hasNote) {
    res = await env.DB.prepare(
      "UPDATE feedback_submissions SET status = ?, operator_note = ?, updated_at = ? WHERE id = ?"
    )
      .bind(status, note, now, feedbackId)
      .run();
  } else {
    res = await env.DB.prepare(
      "UPDATE feedback_submissions SET status = ?, updated_at = ? WHERE id = ?"
    )
      .bind(status, now, feedbackId)
      .run();
  }
  if (!res.meta?.changes) {
    return errorResponse(404, "not_found", "Feedback ID not found.");
  }
  const updated = await env.DB.prepare(
    "SELECT id, status, operator_note, updated_at FROM feedback_submissions WHERE id = ?"
  )
    .bind(feedbackId)
    .first();
  return jsonResponse({
    id: updated.id,
    status: updated.status,
    operator_note: updated.operator_note || "",
    updated_at: updated.updated_at,
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/g, "") || "/";
    const method = request.method.toUpperCase();

    if (method === "GET" && path === "/health") {
      return jsonResponse({
        ok: true,
        service: "wow-companion-gateway",
        default_protocol: "openai",
        feedback: true,
        providers: {
          openai: Boolean(env.OPENAI_API_KEY),
          anthropic: isAnthropicEnabled(env) && Boolean(env.ANTHROPIC_API_KEY),
        },
      });
    }
    if (method === "GET" && path === "/v1/usage") {
      return handleTesterUsage(request, env);
    }
    if (method === "POST" && path === "/v1/feedback") {
      return handleSubmitFeedback(request, env);
    }
    if (method === "POST" && path === "/v1/chat/completions") {
      return handleProxyTurn(request, env, "openai");
    }
    if (method === "POST" && path === "/v1/responses") {
      return handleProxyTurn(request, env, "openai_responses");
    }
    if (method === "POST" && path === "/v1/messages") {
      return handleProxyTurn(request, env, "anthropic");
    }
    if (method === "POST" && path === "/admin/keys") {
      return handleAdminCreateKey(request, env, url);
    }
    if (method === "GET" && path === "/admin/usage") {
      return handleAdminUsage(request, env);
    }
    if (method === "GET" && path === "/admin/feedback") {
      return handleAdminListFeedback(request, env, url);
    }
    const feedbackStatusMatch = path.match(/^\/admin\/feedback\/([A-Za-z0-9_-]+)\/status$/);
    if (method === "POST" && feedbackStatusMatch) {
      return handleAdminUpdateFeedbackStatus(request, env, feedbackStatusMatch[1]);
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
