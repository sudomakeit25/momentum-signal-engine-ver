// Checks the web app's /api/wake without a network: fetch, the clock and the pause are stood in for.
//   node wake.check.cjs <frontend dir>    (run by tests/test_wake_from_web.py)
const assert = require("assert");
const { load, src } = require("./load.cjs")(process.argv[2]);
process.env.NEXT_PUBLIC_API_URL = "https://backend.example";
const route = load(src("app", "api", "wake", "route.ts"));
let n = 0;

/** What the route answers when the backend gives `answers` in turn ({status, takes} in seconds, or an error); the last goes on for ever.
 * It is called by `agent`, at `at`. */
async function wake(answers, agent = "curl/8.7.1", at = "2026-12-28T18:00:00Z") {
  const asked = [], pauses = [], log = [], real = { now: Date.now, fetch: global.fetch, timeout: AbortSignal.timeout, set: global.setTimeout, error: console.error };
  let clock = Date.parse(at);
  const start = clock;
  Date.now = () => clock;
  AbortSignal.timeout = (ms) => ({ ms });
  console.error = (line) => log.push(line);
  global.setTimeout = (done, ms) => { pauses.push(ms); clock += ms; done(); };
  global.fetch = async (url, options) => {
    const answer = answers[Math.min(asked.length, answers.length - 1)];
    asked.push({ at: (clock - start) / 1000, url, ...options });
    const takes = (answer.takes ?? 0) * 1000;
    if (takes > options.signal.ms) { clock += options.signal.ms; throw Object.assign(new Error("late"), { name: "TimeoutError" }); }
    clock += takes;
    if (answer.error) throw Object.assign(new Error("no"), { name: answer.error });
    return new Response(null, { status: answer.status, headers: answer.says ? { "x-render-routing": answer.says } : {} });
  };
  try {
    const r = await route.GET(new Request("https://web.example/api/wake", { headers: { "User-Agent": agent } }));
    return { status: r.status, body: await r.json(), kept: r.headers.get("cache-control"), asked, pauses, log, took: (clock - start) / 1000 };
  } finally {
    Object.assign(Date, { now: real.now });
    Object.assign(AbortSignal, { timeout: real.timeout });
    Object.assign(global, { fetch: real.fetch, setTimeout: real.set });
    console.error = real.error;
  }
}

const checks = {
  "a sleeping backend is waited for": async () => {
    const got = await wake([{ status: 200, takes: 47.5 }]);
    assert.deepStrictEqual([got.status, got.body, got.asked.length, got.log, got.kept], [200, { awake: true, seconds: 48 }, 1, [], null]);
    const { url, cache, headers } = got.asked[0];
    assert.deepStrictEqual({ url, cache, headers }, { url: "https://backend.example/health", cache: "no-store", headers: { "User-Agent": "mse-wake/1.0" } });
  },
  "one that is up answers at once": async () => assert.deepStrictEqual((await wake([{ status: 200, takes: 0.2 }])).body, { awake: true, seconds: 0 }),
  "turned away, it asks again and says what it was told": async () => {
    const got = await wake([{ status: 503, takes: 1, says: "hibernate-wake-error" }, { status: 503, says: "hibernate-wake-error" }, { error: "TypeError" }, { status: 200, takes: 30 }]);
    assert.deepStrictEqual([got.status, got.body, got.asked.map((a) => a.at)],
      [200, { awake: true, seconds: 46, after: "HTTP 503 hibernate-wake-error, then TypeError" }, [0, 6, 11, 16]]);
  },
  "turned away and then held for good, it still answers within the time": async () => {
    const got = await wake([{ status: 503, takes: 1 }, { status: 200, takes: 90 }]);
    assert.deepStrictEqual([got.status, got.body, got.took], [503, { awake: false, error: "HTTP 503, then TimeoutError" }, 55]);
  },
  "it says so when the backend stays away, within the time Vercel gives": async () => {
    for (const [answer, error] of [[{ status: 503, takes: 1 }, "HTTP 503"], [{ error: "TypeError" }, "TypeError"], [{ status: 200, takes: 90 }, "TimeoutError"], [{ status: 404 }, "HTTP 404"],
      [{ status: 503, says: "hibernate-wake-error" }, "HTTP 503 hibernate-wake-error"]]) {
      const got = await wake([answer]);
      assert.deepStrictEqual([got.status, got.body, got.log], [503, { awake: false, error }, [`The backend did not wake: ${error}`]]);
      assert.ok(got.took >= 50 && got.took < route.maxDuration - 3 && got.asked.length <= 12, `${error}: ${got.took} s, ${got.asked.length} requests`);
    }
  },
  "Vercel's call before four in New York is turned away, in winter and summer; one by hand is not": async () => {
    const asks = async (at, agent) => { const got = await wake([{ status: 200 }], agent, at); return [got.status, got.asked.length, got.body.skipped ?? null, got.log]; };
    const [away, asked] = [[200, 0, "before 4:00 in New York", []], [200, 1, null, []]];
    for (const [at, expected] of [["2026-12-28T08:00:00Z", away], ["2026-12-28T08:59:59Z", away], ["2026-12-28T09:00:00Z", asked], ["2027-06-28T07:59:59Z", away], ["2027-06-28T08:00:00Z", asked],
      ["2026-12-28T05:00:00Z", away], ["2026-12-28T20:59:00Z", asked], ["2026-12-29T03:00:00Z", asked]]) {                // midnight, the last job, ten in the evening
      assert.deepStrictEqual([await asks(at, "vercel-cron/1.0"), await asks(at)], [expected, asked], at);
    }
  },
  // The edge runtime would end it after 25 seconds.
  "it is worked out at each call, not once at the build": async () => assert.deepStrictEqual([route.dynamic, route.maxDuration, route.runtime], ["force-dynamic", 60, undefined]),
  "it asks at the root of the backend's address": async () => {
    for (const [address, url] of [["https://backend.example/api/", "https://backend.example/health"], ["", "http://localhost:8000/health"]]) {
      process.env.NEXT_PUBLIC_API_URL = address;
      assert.strictEqual((await wake([{ status: 200 }])).asked[0].url, url);
    }
  },
};
(async () => {
  for (const [name, fn] of Object.entries(checks)) {
    try { await fn(); } catch (e) { console.error(`FAILED: ${name}`); throw e; }
    n += 1;
  }
  console.log(`${n} checks passed`);
})().catch((e) => { console.error(e); process.exit(1); });
