import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";

const SYNTH_ADMIN = "adm_" + "synthetic000011112222";
const SYNTH_ANTHROPIC = "sk-ant-" + "upstream000011112222";
const SYNTH_OPENAI = "sk-" + "upstream000011112222";

function createMockD1() {
  const keys = new Map(); // id -> row
  const events = [];

  function exec(sql, params) {
    const q = sql.replace(/\s+/g, " ").trim();
    if (q.startsWith("INSERT INTO api_keys")) {
      const [id, key_hash, key_hint, label, budget_usd_micros, rpm_limit, max_output_tokens, created_at, expires_at] = params;
      keys.set(id, {
        id,
        key_hash,
        key_hint,
        label,
        budget_usd_micros,
        spent_usd_micros: 0,
        rpm_limit,
        max_output_tokens,
        created_at,
        expires_at,
        revoked_at: null,
        last_used_at: null,
      });
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("SELECT * FROM api_keys WHERE key_hash = ?")) {
      const [hash] = params;
      for (const row of keys.values()) {
        if (row.key_hash === hash) return { ...row };
      }
      return null;
    }
    if (q.startsWith("SELECT COUNT(*) AS cnt FROM usage_events WHERE key_id = ? AND created_at >= ?")) {
      const [keyId, since] = params;
      const cnt = events.filter((e) => e.key_id === keyId && e.created_at >= since).length;
      return { cnt };
    }
    if (q.startsWith("INSERT INTO usage_events")) {
      const [
        key_id, created_at, tier, protocol, model,
        input_tokens, cache_read_tokens, cache_write_tokens,
        output_tokens, web_searches, est_usd_micros, status_code, latency_ms,
      ] = params;
      events.push({
        key_id, created_at, tier, protocol, model,
        input_tokens, cache_read_tokens, cache_write_tokens,
        output_tokens, web_searches, est_usd_micros, status_code, latency_ms,
      });
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET spent_usd_micros = spent_usd_micros + ?, last_used_at = ? WHERE id = ?")) {
      const [delta, lastUsed, id] = params;
      const row = keys.get(id);
      if (!row) return { meta: { changes: 0 } };
      row.spent_usd_micros += delta;
      row.last_used_at = lastUsed;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET budget_usd_micros = budget_usd_micros + ? WHERE id = ?")) {
      const [delta, id] = params;
      const row = keys.get(id);
      if (!row) return { meta: { changes: 0 } };
      row.budget_usd_micros += delta;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET budget_usd_micros = ? WHERE id = ?")) {
      const [budget, id] = params;
      const row = keys.get(id);
      if (!row) return { meta: { changes: 0 } };
      row.budget_usd_micros = budget;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET revoked_at = ? WHERE id = ?")) {
      const [revokedAt, id] = params;
      const row = keys.get(id);
      if (!row) return { meta: { changes: 0 } };
      row.revoked_at = revokedAt;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("SELECT id, label, budget_usd_micros, spent_usd_micros FROM api_keys WHERE id = ?")) {
      const row = keys.get(params[0]);
      return row ? { ...row } : null;
    }
    if (q.startsWith("SELECT id, key_hint, label, budget_usd_micros")) {
      return { results: Array.from(keys.values()).map((r) => ({ ...r })) };
    }
    if (q.includes("FROM usage_events WHERE key_id = ? GROUP BY tier")) {
      const [keyId] = params;
      const groups = new Map();
      for (const e of events.filter((ev) => ev.key_id === keyId)) {
        const g = groups.get(e.tier) || {
          tier: e.tier,
          turns: 0,
          input_tokens: 0,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          output_tokens: 0,
          web_searches: 0,
          spent_micros: 0,
        };
        g.turns += 1;
        g.input_tokens += e.input_tokens + e.cache_read_tokens;
        g.cache_read_tokens += e.cache_read_tokens;
        g.cache_write_tokens += e.cache_write_tokens;
        g.output_tokens += e.output_tokens;
        g.web_searches += e.web_searches;
        g.spent_micros += e.est_usd_micros;
        groups.set(e.tier, g);
      }
      return { results: Array.from(groups.values()) };
    }
    if (q.includes("FROM usage_events GROUP BY key_id, tier")) {
      const groups = new Map();
      for (const e of events) {
        const k = `${e.key_id}:${e.tier}`;
        const g = groups.get(k) || {
          key_id: e.key_id,
          tier: e.tier,
          turns: 0,
          input_tokens: 0,
          cache_read_tokens: 0,
          cache_write_tokens: 0,
          output_tokens: 0,
          web_searches: 0,
          spent_micros: 0,
        };
        g.turns += 1;
        g.input_tokens += e.input_tokens + e.cache_read_tokens;
        g.cache_read_tokens += e.cache_read_tokens;
        g.cache_write_tokens += e.cache_write_tokens;
        g.output_tokens += e.output_tokens;
        g.web_searches += e.web_searches;
        g.spent_micros += e.est_usd_micros;
        groups.set(k, g);
      }
      return { results: Array.from(groups.values()) };
    }
    throw new Error(`Unexpected mock SQL: ${q}`);
  }

  return {
    _keys: keys,
    _events: events,
    prepare(sql) {
      let bound = [];
      return {
        bind(...args) {
          bound = args;
          return this;
        },
        async first() {
          return exec(sql, bound);
        },
        async all() {
          return exec(sql, bound);
        },
        async run() {
          return exec(sql, bound);
        },
        _exec() {
          return exec(sql, bound);
        },
      };
    },
    async batch(stmts) {
      return stmts.map((s) => s._exec());
    },
  };
}

test("gateway lifecycle: mint key, proxy anthropic + openai, enforce budget 402, top-up, and revoke", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    ANTHROPIC_API_KEY: SYNTH_ANTHROPIC,
    OPENAI_API_KEY: SYNTH_OPENAI,
    OPENAI_UPSTREAM_BASE: "https://api.openai.com/v1",
    ALLOWED_MODELS: "",
  };
  const upstreamCalls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    upstreamCalls.push({ url: String(url), headers: init.headers, body: JSON.parse(init.body) });
    if (String(url).includes("anthropic.com")) {
      return new Response(
        JSON.stringify({
          id: "msg_1",
          content: [{ type: "text", text: "Vision reply" }],
          usage: { input_tokens: 1500, cache_read_input_tokens: 400, cache_creation_input_tokens: 200, output_tokens: 200 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    return new Response(
      JSON.stringify({
        choices: [{ message: { role: "assistant", content: "OpenAI reply" } }],
        usage: { prompt_tokens: 500, completion_tokens: 100 },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    // 1. Health & unauthorized admin guard
    const h = await worker.fetch(new Request("https://gw.example.workers.dev/health"), env);
    assert.equal(h.status, 200);
    const unauth = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", { method: "POST", body: "{}" }),
      env
    );
    assert.equal(unauth.status, 401);

    // 2. Mint capped tester key ($0.002 cap so one turn hits budget!)
    const mintResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ label: "tester-01", budget_usd: 0.002, rpm_limit: 10, protocol: "anthropic" }),
      }),
      env
    );
    assert.equal(mintResp.status, 201);
    const minted = await mintResp.json();
    assert.ok(minted.key.startsWith("wfh_live_"));
    assert.ok(minted.invite_token.startsWith("wfh1:"));
    // Raw key is NEVER stored in DB
    const stored = db._keys.get(minted.id);
    assert.notEqual(stored.key_hash, minted.key);

    // 3. Disallowed model blocked before upstream call
    const badModel = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/messages", {
        method: "POST",
        headers: { "x-api-key": minted.key, "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-opus-4-expensive", messages: [{ role: "user", content: "hi" }] }),
      }),
      env
    );
    assert.equal(badModel.status, 400);
    assert.equal(upstreamCalls.length, 0);

    // 4. Valid Anthropic vision call succeeds, clamps max_tokens, logs metadata only
    const okResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/messages", {
        method: "POST",
        headers: { "x-api-key": minted.key, "X-WFH-Tier": "vision", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-haiku-4-5", max_tokens: 99999, messages: [{ role: "user", content: "secret whisper text" }] }),
      }),
      env
    );
    assert.equal(okResp.status, 200);
    assert.equal(upstreamCalls[0].headers["x-api-key"], SYNTH_ANTHROPIC);
    assert.equal(upstreamCalls[0].body.max_tokens, 2048);
    assert.ok(okResp.headers.get("X-WFH-Remaining-USD"));
    // Privacy check: prompt content never appears in usage_events
    assert.ok(!JSON.stringify(db._events).includes("secret whisper text"));

    // 5. Budget now exhausted ($0.0025 spent >= $0.002 cap) -> HTTP 402 before hitting upstream!
    const capResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/messages", {
        method: "POST",
        headers: { "x-api-key": minted.key, "X-WFH-Tier": "vision", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-haiku-4-5", messages: [{ role: "user", content: "again" }] }),
      }),
      env
    );
    assert.equal(capResp.status, 402);
    assert.equal(upstreamCalls.length, 1);

    // 6. Top up budget via admin endpoint -> OpenAI-compatible turn succeeds!
    const topup = await worker.fetch(
      new Request(`https://gw.example.workers.dev/admin/keys/${minted.id}/budget`, {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ add_usd: 5.0 }),
      }),
      env
    );
    assert.equal(topup.status, 200);

    const oaiResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "X-WFH-Tier": "main", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "gpt-4.1-mini", messages: [{ role: "user", content: "hello" }] }),
      }),
      env
    );
    assert.equal(oaiResp.status, 200);
    assert.equal(upstreamCalls[1].headers.Authorization, `Bearer ${SYNTH_OPENAI}`);

    // 7. Tester usage & Admin usage endpoints report per-tier breakdown
    const uResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/usage", { headers: { Authorization: `Bearer ${minted.key}` } }),
      env
    );
    assert.equal(uResp.status, 200);
    const uJson = await uResp.json();
    assert.equal(uJson.by_tier.vision.turns, 1);
    assert.equal(uJson.by_tier.vision.cache_read_tokens, 400);
    assert.equal(uJson.by_tier.vision.cache_write_tokens, 200);
    assert.equal(uJson.by_tier.main.turns, 1);

    const aResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/usage", { headers: { Authorization: `Bearer ${SYNTH_ADMIN}` } }),
      env
    );
    assert.equal(aResp.status, 200);
    const aJson = await aResp.json();
    assert.equal(aJson.tester_count, 1);
    assert.equal(aJson.testers[0].by_tier.vision.turns, 1);
    assert.equal(aJson.testers[0].by_tier.vision.cache_read_tokens, 400);
    assert.equal(aJson.testers[0].by_tier.vision.cache_write_tokens, 200);

    // 8. Instant revoke blocks tester key immediately with 403
    const revResp = await worker.fetch(
      new Request(`https://gw.example.workers.dev/admin/keys/${minted.id}/revoke`, {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}` },
      }),
      env
    );
    assert.equal(revResp.status, 200);

    const afterRev = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/usage", { headers: { Authorization: `Bearer ${minted.key}` } }),
      env
    );
    assert.equal(afterRev.status, 403);
  } finally {
    globalThis.fetch = origFetch;
  }
});
