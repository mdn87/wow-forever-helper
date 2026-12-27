import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";

const SYNTH_ADMIN = "adm_" + "synthetic000011112222";
const SYNTH_ANTHROPIC = "sk-ant-" + "upstream000011112222";
const SYNTH_OPENAI = "sk-" + "upstream000011112222";
const SYNTH_ORG = "org-" + "synthetic00001111";

function createMockD1() {
  const keys = new Map(); // id -> row
  const events = [];
  const reservations = new Map(); // reservation_id -> { id, key_id, reserved_micros, created_at, expires_at }
  const feedbacks = []; // feedback_submissions rows

  function activeReservedFor(keyId, now) {
    let total = 0;
    for (const r of reservations.values()) {
      if (r.key_id === keyId && r.expires_at > now) {
        total += r.reserved_micros;
      }
    }
    return total;
  }

  function activeInflightCount(keyId, now) {
    let cnt = 0;
    for (const r of reservations.values()) {
      if (r.key_id === keyId && r.expires_at > now) {
        cnt += 1;
      }
    }
    return cnt;
  }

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
        reserved_usd_micros: 0,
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
    if (q.startsWith("SELECT * FROM api_keys WHERE id = ?")) {
      const row = keys.get(params[0]);
      return row ? { ...row } : null;
    }
    if (q.startsWith("SELECT COALESCE(SUM(reserved_micros), 0) AS total_reserved FROM inflight_reservations")) {
      const [keyId, now] = params;
      return { total_reserved: activeReservedFor(keyId, now) };
    }
    if (q.startsWith("DELETE FROM inflight_reservations WHERE key_id = ? AND expires_at <= ?")) {
      const [keyId, now] = params;
      let removed = 0;
      for (const [rid, r] of reservations.entries()) {
        if (r.key_id === keyId && r.expires_at <= now) {
          reservations.delete(rid);
          removed += 1;
        }
      }
      return { meta: { changes: removed } };
    }
    if (q.startsWith("DELETE FROM inflight_reservations WHERE id = ?")) {
      const [rid] = params;
      const existed = reservations.delete(rid);
      return { meta: { changes: existed ? 1 : 0 } };
    }
    if (q.startsWith("INSERT INTO inflight_reservations (id, key_id, reserved_micros, created_at, expires_at)")) {
      const [
        resId,
        reserveMicros,
        createdAt,
        expiresAt,
        keyId,
        nowCheck,
        _resKeyId,
        nowRes,
        reserveCheck,
        _evKeyId,
        since60,
        _cntKeyId,
        nowCnt,
      ] = params;
      const row = keys.get(keyId);
      if (!row) return { meta: { changes: 0 } };
      if (row.revoked_at) return { meta: { changes: 0 } };
      if (row.expires_at && row.expires_at <= nowCheck) return { meta: { changes: 0 } };
      const liveRes = activeReservedFor(keyId, nowRes);
      if (row.spent_usd_micros + liveRes + reserveCheck > row.budget_usd_micros) {
        return { meta: { changes: 0 } };
      }
      const recentEvents = events.filter((e) => e.key_id === keyId && e.created_at >= since60).length;
      const inflightCnt = activeInflightCount(keyId, nowCnt);
      if (recentEvents + inflightCnt >= row.rpm_limit) {
        return { meta: { changes: 0 } };
      }
      reservations.set(resId, {
        id: resId,
        key_id: keyId,
        reserved_micros: reserveMicros,
        created_at: createdAt,
        expires_at: expiresAt,
      });
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET reserved_usd_micros = COALESCE")) {
      const [keyId, now, targetId] = params;
      const row = keys.get(targetId);
      if (!row) return { meta: { changes: 0 } };
      row.reserved_usd_micros = activeReservedFor(keyId, now);
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE api_keys SET spent_usd_micros = spent_usd_micros + ?, reserved_usd_micros = COALESCE")) {
      const [delta, keyId, doneAt, lastUsed, targetId] = params;
      const row = keys.get(targetId);
      if (!row) return { meta: { changes: 0 } };
      row.spent_usd_micros += delta;
      row.reserved_usd_micros = activeReservedFor(keyId, doneAt);
      row.last_used_at = lastUsed;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("SELECT COUNT(*) AS cnt FROM usage_events WHERE key_id = ? AND created_at >= ?")) {
      const [keyId, since] = params;
      const cnt = events.filter((e) => e.key_id === keyId && e.created_at >= since).length;
      return { cnt };
    }
    if (q.startsWith("SELECT COUNT(*) AS cnt FROM inflight_reservations WHERE key_id = ? AND expires_at > ?")) {
      const [keyId, now] = params;
      return { cnt: activeInflightCount(keyId, now) };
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
    if (q.startsWith("SELECT id, label, budget_usd_micros, spent_usd_micros")) {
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
    if (q.startsWith("INSERT INTO feedback_submissions")) {
      const [
        id,
        created_at,
        source,
        category,
        feature_area,
        message,
        app_version,
        ui_mode,
        edition,
        behavioral_json,
        keyId,
        nowCheck,
        _cntKeyId,
        sinceHour,
        maxPerHour,
      ] = params;
      const row = keys.get(keyId);
      if (!row || row.revoked_at) return { meta: { changes: 0 } };
      if (row.expires_at && row.expires_at <= nowCheck) return { meta: { changes: 0 } };
      const recentCount = feedbacks.filter((f) => f.key_id === keyId && f.created_at >= sinceHour).length;
      if (recentCount >= maxPerHour) return { meta: { changes: 0 } };
      feedbacks.push({
        id,
        key_id: keyId,
        created_at,
        source,
        category,
        feature_area,
        message,
        app_version,
        ui_mode,
        edition,
        behavioral_json,
        status: "new",
        operator_note: "",
        updated_at: null,
      });
      return { meta: { changes: 1 } };
    }
    if (q.includes("FROM feedback_submissions f LEFT JOIN api_keys k ON k.id = f.key_id")) {
      let rows = feedbacks.map((f) => {
        const k = keys.get(f.key_id);
        return {
          ...f,
          tester_label: k?.label || "",
          key_hint: k?.key_hint || "",
        };
      });
      let pIdx = 0;
      if (q.includes("f.status = ?")) {
        const st = params[pIdx++];
        rows = rows.filter((r) => r.status === st);
      }
      if (q.includes("f.key_id = ?")) {
        const kid = params[pIdx++];
        rows = rows.filter((r) => r.key_id === kid);
      }
      if (q.includes("f.feature_area = ?")) {
        const area = params[pIdx++];
        rows = rows.filter((r) => r.feature_area === area);
      }
      if (q.includes("f.category = ?")) {
        const cat = params[pIdx++];
        rows = rows.filter((r) => r.category === cat);
      }
      const limit = Number(params[pIdx] ?? 50);
      rows.sort((a, b) => b.created_at - a.created_at);
      return { results: rows.slice(0, limit) };
    }
    if (q.startsWith("UPDATE feedback_submissions SET status = ?, operator_note = ?, updated_at = ? WHERE id = ?")) {
      const [status, note, updatedAt, id] = params;
      const item = feedbacks.find((f) => f.id === id);
      if (!item) return { meta: { changes: 0 } };
      item.status = status;
      item.operator_note = note;
      item.updated_at = updatedAt;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("UPDATE feedback_submissions SET status = ?, updated_at = ? WHERE id = ?")) {
      const [status, updatedAt, id] = params;
      const item = feedbacks.find((f) => f.id === id);
      if (!item) return { meta: { changes: 0 } };
      item.status = status;
      item.updated_at = updatedAt;
      return { meta: { changes: 1 } };
    }
    if (q.startsWith("SELECT id, status, operator_note, updated_at FROM feedback_submissions WHERE id = ?")) {
      const item = feedbacks.find((f) => f.id === params[0]);
      return item ? { ...item } : null;
    }
    throw new Error(`Unexpected mock SQL: ${q}`);
  }

  return {
    _keys: keys,
    _events: events,
    _reservations: reservations,
    _feedbacks: feedbacks,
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
      // Execute sequentially inside one synchronous JS turn, matching D1's atomic single-transaction batch.
      return stmts.map((s) => s._exec());
    },
  };
}

test("OpenAI-primary lifecycle: Anthropic disabled by default, no fallback, Responses web_search, budget, top-up, and revoke", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    OPENAI_API_KEY: SYNTH_OPENAI,
    OPENAI_UPSTREAM_BASE: "https://api.openai.com/v1",
    OPENAI_ORG_ID: SYNTH_ORG,
    ANTHROPIC_API_KEY: SYNTH_ANTHROPIC,
    ENABLE_ANTHROPIC: "false",
    ALLOWED_MODELS: "",
  };
  const upstreamCalls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    const u = String(url);
    const body = JSON.parse(init.body);
    upstreamCalls.push({ url: u, headers: init.headers, body });
    if (u.endsWith("/responses")) {
      return new Response(
        JSON.stringify({
          id: "resp_1",
          status: "completed",
          output: [
            { id: "ws_1", type: "web_search_call", status: "completed" },
            {
              id: "msg_1",
              type: "message",
              role: "assistant",
              content: [{ type: "output_text", text: "Red Linen Goods drops from Defias in Elwynn." }],
            },
          ],
          usage: {
            input_tokens: 1200,
            input_tokens_details: { cached_tokens: 400 },
            output_tokens: 120,
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (u.endsWith("/chat/completions")) {
      return new Response(
        JSON.stringify({
          choices: [{ message: { role: "assistant", content: "OpenAI mini reply" } }],
          usage: {
            prompt_tokens: 1500,
            prompt_tokens_details: { cached_tokens: 500 },
            completion_tokens: 200,
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (u.includes("anthropic.com")) {
      return new Response(
        JSON.stringify({
          id: "msg_a1",
          content: [{ type: "text", text: "Optional Anthropic reply" }],
          usage: { input_tokens: 400, cache_read_input_tokens: 100, cache_creation_input_tokens: 50, output_tokens: 80 },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    throw new Error(`Unexpected upstream URL: ${u}`);
  };

  try {
    // 1. Health reports OpenAI active and Anthropic disabled; unauthorized admin blocked.
    const h = await worker.fetch(new Request("https://gw.example.workers.dev/health"), env);
    assert.equal(h.status, 200);
    const hJson = await h.json();
    assert.equal(hJson.default_protocol, "openai");
    assert.deepEqual(hJson.providers, { openai: true, anthropic: false });

    const unauth = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", { method: "POST", body: "{}" }),
      env
    );
    assert.equal(unauth.status, 401);

    // 2. Minting an Anthropic key while ENABLE_ANTHROPIC=false is rejected; default protocol is openai!
    const blockedAntMint = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ label: "blocked-ant", budget_usd: 1.0, protocol: "anthropic" }),
      }),
      env
    );
    assert.equal(blockedAntMint.status, 400);

    const mintResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ label: "tester-01", budget_usd: 0.0007, rpm_limit: 10 }),
      }),
      env
    );
    assert.equal(mintResp.status, 201);
    const minted = await mintResp.json();
    assert.equal(minted.protocol, "openai");
    assert.ok(minted.key.startsWith("wfh_live_"));
    assert.ok(minted.invite_token.startsWith("wfh1:"));
    assert.notEqual(db._keys.get(minted.id).key_hash, minted.key);

    // 3. Anthropic endpoint /v1/messages is hard-blocked (403 provider_disabled) with ZERO upstream call!
    const antDisabled = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/messages", {
        method: "POST",
        headers: { "x-api-key": minted.key, "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-haiku-5-5", messages: [{ role: "user", content: "hi" }] }),
      }),
      env
    );
    assert.equal(antDisabled.status, 403);
    assert.equal(upstreamCalls.length, 0);

    // 4. Disallowed model blocked before upstream call.
    const badModel = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-sonnet-5-5", messages: [{ role: "user", content: "hi" }] }),
      }),
      env
    );
    assert.equal(badModel.status, 400);
    assert.equal(upstreamCalls.length, 0);

    // 5. Valid OpenAI Chat Completions call forwards OpenAI-Organization, clamps max_tokens, and logs zero content.
    const okResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "X-WFH-Tier": "main", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "gpt-4.1-mini", max_tokens: 99999, messages: [{ role: "user", content: "secret whisper text" }] }),
      }),
      env
    );
    assert.equal(okResp.status, 200);
    assert.equal(upstreamCalls[0].headers.Authorization, `Bearer ${SYNTH_OPENAI}`);
    assert.equal(upstreamCalls[0].headers["OpenAI-Organization"], SYNTH_ORG);
    assert.ok(upstreamCalls[0].body.max_tokens <= 2048);
    assert.ok(!JSON.stringify(db._events).includes("secret whisper text"));
    assert.equal(db._reservations.size, 0);

    // 6. Budget exhausted ($0.00077 spent >= $0.0007 cap) -> HTTP 402 before touching upstream!
    const capResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "X-WFH-Tier": "main", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "gpt-4.1-mini", messages: [{ role: "user", content: "again" }] }),
      }),
      env
    );
    assert.equal(capResp.status, 402);
    assert.equal(upstreamCalls.length, 1);

    // 7. Top up budget -> OpenAI Responses API (/v1/responses) enforces store=false & counts web_search_call!
    const topup = await worker.fetch(
      new Request(`https://gw.example.workers.dev/admin/keys/${minted.id}/budget`, {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ add_usd: 5.0 }),
      }),
      env
    );
    assert.equal(topup.status, 200);

    const respApiCall = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/responses", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "X-WFH-Tier": "scout", "Content-Type": "application/json" },
        body: JSON.stringify({
          model: "gpt-4.1-mini",
          input: "Where does Red Linen Goods drop?",
          tools: [{ type: "web_search" }],
          store: true,
        }),
      }),
      env
    );
    assert.equal(respApiCall.status, 200);
    assert.equal(upstreamCalls[1].url, "https://api.openai.com/v1/responses");
    assert.equal(upstreamCalls[1].body.store, false);
    assert.equal(upstreamCalls[1].headers["OpenAI-Organization"], SYNTH_ORG);

    // 8. Usage endpoints report cache_read_tokens and web_searches accurately.
    const uResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/usage", { headers: { Authorization: `Bearer ${minted.key}` } }),
      env
    );
    assert.equal(uResp.status, 200);
    const uJson = await uResp.json();
    assert.equal(uJson.reserved_usd, 0);
    assert.equal(uJson.by_tier.main.turns, 1);
    assert.equal(uJson.by_tier.main.cache_read_tokens, 500);
    assert.equal(uJson.by_tier.scout.turns, 1);
    assert.equal(uJson.by_tier.scout.web_searches, 1);
    assert.equal(uJson.by_tier.scout.cache_read_tokens, 400);

    const aResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/usage", { headers: { Authorization: `Bearer ${SYNTH_ADMIN}` } }),
      env
    );
    assert.equal(aResp.status, 200);
    const aJson = await aResp.json();
    assert.equal(aJson.tester_count, 1);
    assert.equal(aJson.testers[0].by_tier.scout.web_searches, 1);

    // 9. Optional Anthropic works ONLY when ENABLE_ANTHROPIC="true" is explicitly set.
    const antOnResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/messages", {
        method: "POST",
        headers: { "x-api-key": minted.key, "X-WFH-Tier": "kickoff", "Content-Type": "application/json" },
        body: JSON.stringify({ model: "claude-haiku-5-5", messages: [{ role: "user", content: "hi" }] }),
      }),
      { ...env, ENABLE_ANTHROPIC: "true" }
    );
    assert.equal(antOnResp.status, 200);
    assert.equal(upstreamCalls[2].url, "https://api.anthropic.com/v1/messages");

    // 10. Instant revoke blocks immediately with 403.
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

test("PR #51 P1: concurrent requests cannot bypass spending cap or RPM limit", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    OPENAI_API_KEY: SYNTH_OPENAI,
    OPENAI_UPSTREAM_BASE: "https://api.openai.com/v1",
    ENABLE_ANTHROPIC: "false",
    ALLOWED_MODELS: "",
  };
  let upstreamHitCount = 0;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    upstreamHitCount += 1;
    // Delayed upstream simulates 10 concurrent in-flight requests overlapping!
    await new Promise((r) => setTimeout(r, 40));
    return new Response(
      JSON.stringify({
        choices: [{ message: { role: "assistant", content: "ok" } }],
        usage: { prompt_tokens: 500, completion_tokens: 200 },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    // Scenario A (exact PR #51 repro): $0.001 budget + rpm_limit=1, 10 simultaneous requests!
    const mintA = await (
      await worker.fetch(
        new Request("https://gw.example.workers.dev/admin/keys", {
          method: "POST",
          headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
          body: JSON.stringify({ label: "race-rpm-and-cap", budget_usd: 0.001, rpm_limit: 1 }),
        }),
        env
      )
    ).json();

    const burstA = await Promise.all(
      Array.from({ length: 10 }, () =>
        worker.fetch(
          new Request("https://gw.example.workers.dev/v1/chat/completions", {
            method: "POST",
            headers: { Authorization: `Bearer ${mintA.key}`, "X-WFH-Tier": "main", "Content-Type": "application/json" },
            body: JSON.stringify({ model: "gpt-4.1-mini", max_tokens: 512, messages: [{ role: "user", content: "race test" }] }),
          }),
          env
        )
      )
    );
    const statusesA = burstA.map((r) => r.status);
    assert.equal(statusesA.filter((s) => s === 200).length, 1, `Expected exactly 1 success, got: ${statusesA}`);
    assert.equal(statusesA.filter((s) => s === 402 || s === 429).length, 9);
    assert.equal(upstreamHitCount, 1);
    assert.equal(db._reservations.size, 0);
    assert.ok(db._keys.get(mintA.id).spent_usd_micros <= 1000);

    // Scenario B (pure concurrent budget race with high RPM=50): $0.001 budget, 10 simultaneous requests!
    upstreamHitCount = 0;
    const mintB = await (
      await worker.fetch(
        new Request("https://gw.example.workers.dev/admin/keys", {
          method: "POST",
          headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
          body: JSON.stringify({ label: "race-budget-only", budget_usd: 0.001, rpm_limit: 50 }),
        }),
        env
      )
    ).json();

    const burstB = await Promise.all(
      Array.from({ length: 10 }, () =>
        worker.fetch(
          new Request("https://gw.example.workers.dev/v1/chat/completions", {
            method: "POST",
            headers: { Authorization: `Bearer ${mintB.key}`, "X-WFH-Tier": "main", "Content-Type": "application/json" },
            body: JSON.stringify({ model: "gpt-4.1-mini", max_tokens: 1024, messages: [{ role: "user", content: "budget race" }] }),
          }),
          env
        )
      )
    );
    const statusesB = burstB.map((r) => r.status);
    assert.equal(statusesB.filter((s) => s === 200).length, 1, `Expected exactly 1 success under tight budget, got: ${statusesB}`);
    assert.equal(statusesB.filter((s) => s === 402).length, 9);
    assert.equal(upstreamHitCount, 1);
    assert.equal(db._reservations.size, 0);
    assert.equal(db._keys.get(mintB.id).reserved_usd_micros, 0);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("stale reservation expiry and upstream transport error release reservations cleanly (and never fallback to Anthropic)", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    OPENAI_API_KEY: SYNTH_OPENAI,
    ANTHROPIC_API_KEY: SYNTH_ANTHROPIC,
    ENABLE_ANTHROPIC: "false",
  };
  let calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    calls.push(String(url));
    if (calls.length === 1) {
      throw new Error("Simulated upstream disconnect");
    }
    return new Response(
      JSON.stringify({
        choices: [{ message: { role: "assistant", content: "Recovered cleanly" } }],
        usage: { prompt_tokens: 100, completion_tokens: 20 },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    const minted = await (
      await worker.fetch(
        new Request("https://gw.example.workers.dev/admin/keys", {
          method: "POST",
          headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
          body: JSON.stringify({ label: "stale-test", budget_usd: 0.01, rpm_limit: 5 }),
        }),
        env
      )
    ).json();

    // Seed an expired stale reservation locking the entire $0.01 budget (simulating a crashed Worker isolate).
    const past = Math.floor(Date.now() / 1000) - 600;
    db._reservations.set("res_stale", {
      id: "res_stale",
      key_id: minted.id,
      reserved_micros: 10_000,
      created_at: past - 180,
      expires_at: past,
    });
    db._keys.get(minted.id).reserved_usd_micros = 10_000;

    // Call 1 throws during upstream fetch -> must release reservation and NEVER fall back to Anthropic!
    await assert.rejects(
      () =>
        worker.fetch(
          new Request("https://gw.example.workers.dev/v1/chat/completions", {
            method: "POST",
            headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
            body: JSON.stringify({ model: "gpt-4.1-mini", messages: [{ role: "user", content: "fail once" }] }),
          }),
          env
        ),
      /Simulated upstream disconnect/
    );
    assert.deepEqual(calls, ["https://api.openai.com/v1/chat/completions"]);
    assert.equal(db._reservations.size, 0);
    assert.equal(db._keys.get(minted.id).reserved_usd_micros, 0);

    // Call 2 succeeds cleanly with full budget still intact!
    const ok = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
        body: JSON.stringify({ model: "gpt-4.1-mini", messages: [{ role: "user", content: "succeed" }] }),
      }),
      env
    );
    assert.equal(ok.status, 200);
    assert.equal(db._reservations.size, 0);
    assert.equal(db._keys.get(minted.id).reserved_usd_micros, 0);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("tester feedback: submit, secret scrubbing, zero-budget allowance, rate limit, and admin triage", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    OPENAI_API_KEY: SYNTH_OPENAI,
    ENABLE_ANTHROPIC: "false",
  };

  // /health reports feedback capability
  const health = await (await worker.fetch(new Request("https://gw.example.workers.dev/health"), env)).json();
  assert.equal(health.feedback, true);

  // Mint a tester key whose budget is ALREADY exhausted — feedback must still work (zero AI spend)!
  const minted = await (
    await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ label: "tester-fb-01", budget_usd: 1.0, rpm_limit: 10 }),
      }),
      env
    )
  ).json();
  db._keys.get(minted.id).spent_usd_micros = 1_000_000;

  // Missing auth fails with 401
  const noAuth = await worker.fetch(
    new Request("https://gw.example.workers.dev/v1/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: "Scouts stayed after zone change" }),
    }),
    env
  );
  assert.equal(noAuth.status, 401);

  // Empty message fails with 400
  const emptyResp = await worker.fetch(
    new Request("https://gw.example.workers.dev/v1/feedback", {
      method: "POST",
      headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ message: "   " }),
    }),
    env
  );
  assert.equal(emptyResp.status, 400);

  // Valid submission with scouts behavioral tracking + synthetic sensitive patterns gets scrubbed server-side
  const fakePath = "C:" + "\\Users\\" + "Tester\\AppData\\Local\\test.log";
  const subResp = await worker.fetch(
    new Request("https://gw.example.workers.dev/v1/feedback", {
      method: "POST",
      headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({
        source: "chat_agent",
        category: "bug",
        feature_area: "scouts",
        app_version: "0.1.7",
        ui_mode: "beginner",
        edition: "Classic Forever",
        message: `Scouts stayed after leaving zone; leak test ${minted.key} ${fakePath} Example#0000`,
        behavioral: {
          environment: { app_version: "0.1.7", ui_mode: "beginner" },
          scouts: { active_count: 3, zone: "Elwynn Forest", note: `secret ${SYNTH_OPENAI}` },
        },
      }),
    }),
    env
  );
  assert.equal(subResp.status, 201);
  const subJson = await subResp.json();
  assert.equal(subJson.ok, true);
  assert.ok(subJson.id.startsWith("fb_"));
  assert.equal(subJson.category, "bug");
  assert.equal(subJson.feature_area, "scouts");
  // Zero USD charged!
  assert.equal(db._keys.get(minted.id).spent_usd_micros, 1_000_000);

  // Admin list rejects non-admin
  const unauthAdmin = await worker.fetch(
    new Request("https://gw.example.workers.dev/admin/feedback", {
      headers: { Authorization: `Bearer ${minted.key}` },
    }),
    env
  );
  assert.equal(unauthAdmin.status, 401);

  // Admin list returns scrubbed message + parsed behavioral object + tester label
  const listResp = await worker.fetch(
    new Request("https://gw.example.workers.dev/admin/feedback?status=new&feature_area=scouts", {
      headers: { Authorization: `Bearer ${SYNTH_ADMIN}` },
    }),
    env
  );
  assert.equal(listResp.status, 200);
  const listed = await listResp.json();
  assert.equal(listed.count, 1);
  const item = listed.items[0];
  assert.equal(item.id, subJson.id);
  assert.equal(item.tester_label, "tester-fb-01");
  assert.equal(item.source, "chat_agent");
  assert.ok(!item.message.includes(minted.key));
  assert.ok(!item.message.includes("AppData"));
  assert.ok(!item.message.includes("Example#0000"));
  assert.equal(item.behavioral.scouts.active_count, 3);
  assert.ok(!item.behavioral.scouts.note.includes(SYNTH_OPENAI));

  // Admin triage update
  const updResp = await worker.fetch(
    new Request(`https://gw.example.workers.dev/admin/feedback/${subJson.id}/status`, {
      method: "POST",
      headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
      body: JSON.stringify({ status: "triaged", operator_note: "Reproduced zone falloff edge case" }),
    }),
    env
  );
  assert.equal(updResp.status, 200);
  const updJson = await updResp.json();
  assert.equal(updJson.status, "triaged");
  assert.equal(updJson.operator_note, "Reproduced zone falloff edge case");

  // Filtering by status=new is now empty; status=triaged returns it
  const newOnly = await (
    await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/feedback?status=new", {
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}` },
      }),
      env
    )
  ).json();
  assert.equal(newOnly.count, 0);

  // Hourly per-key rate limit kicks in after 12 submissions
  for (let i = 0; i < 11; i++) {
    const r = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/feedback", {
        method: "POST",
        headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
        body: JSON.stringify({ message: `Extra note ${i + 1}` }),
      }),
      env
    );
    assert.equal(r.status, 201);
  }
  const throttled = await worker.fetch(
    new Request("https://gw.example.workers.dev/v1/feedback", {
      method: "POST",
      headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ message: "13th submission in an hour" }),
    }),
    env
  );
  assert.equal(throttled.status, 429);

  // Revoked key cannot submit feedback
  await worker.fetch(
    new Request(`https://gw.example.workers.dev/admin/keys/${minted.id}/revoke`, {
      method: "POST",
      headers: { Authorization: `Bearer ${SYNTH_ADMIN}` },
    }),
    env
  );
  const revokedResp = await worker.fetch(
    new Request("https://gw.example.workers.dev/v1/feedback", {
      method: "POST",
      headers: { Authorization: `Bearer ${minted.key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ message: "Should fail after revoke" }),
    }),
    env
  );
  assert.equal(revokedResp.status, 403);
});

test("OpenAI allowlist permits gpt-5.4 and forwards reasoning_effort with distinct pricing", async () => {
  const db = createMockD1();
  const env = {
    DB: db,
    ADMIN_TOKEN: SYNTH_ADMIN,
    OPENAI_API_KEY: SYNTH_OPENAI,
    OPENAI_UPSTREAM_BASE: "https://api.openai.com/v1",
    ENABLE_ANTHROPIC: "false",
    ALLOWED_MODELS: "",
  };
  const upstreamCalls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    upstreamCalls.push({ url: String(url), body: JSON.parse(init.body) });
    return new Response(
      JSON.stringify({
        choices: [{ message: { role: "assistant", content: "Smart model reply" } }],
        usage: { prompt_tokens: 1000, completion_tokens: 100 },
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };
  try {
    const mintResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/admin/keys", {
        method: "POST",
        headers: { Authorization: `Bearer ${SYNTH_ADMIN}`, "Content-Type": "application/json" },
        body: JSON.stringify({ label: "smart-tester", budget_usd: 5.0, rpm_limit: 20 }),
      }),
      env
    );
    const minted = await mintResp.json();
    const turnResp = await worker.fetch(
      new Request("https://gw.example.workers.dev/v1/chat/completions", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${minted.key}`,
          "Content-Type": "application/json",
          "X-WFH-Tier": "main",
        },
        body: JSON.stringify({
          model: "gpt-5.4",
          reasoning_effort: "high",
          max_completion_tokens: 1200,
          messages: [{ role: "user", content: "Where should I level next?" }],
        }),
      }),
      env
    );
    assert.equal(turnResp.status, 200);
    assert.equal(upstreamCalls.length, 1);
    assert.equal(upstreamCalls[0].body.model, "gpt-5.4");
    assert.equal(upstreamCalls[0].body.reasoning_effort, "high");
    // 1000 input @ $2.50/M ($0.0025) + 100 output @ $15.00/M ($0.0015) = $0.0040
    assert.equal(Number(turnResp.headers.get("X-WFH-Turn-Cost-USD")), 0.004);
  } finally {
    globalThis.fetch = origFetch;
  }
});
