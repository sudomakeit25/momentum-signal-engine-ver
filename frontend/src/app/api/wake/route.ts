/**
 * GET /api/wake: wakes the backend and says whether it is up.
 *
 * The backend's host puts it to sleep when nobody asks for anything, and a sleeping service cannot wake itself. Once
 * up, it keeps itself awake on weekdays from 4:00 to 16:45 New York time (src/keepalive.py). Vercel calls this on
 * weekdays in each hour from 4:00 to 16:00 (vercel.json, in UTC; on the free plan a job runs once a day at most, at
 * any minute of its hour): twice in the first hour, since a missed call is not made again, and later on for a backend
 * that fell asleep after all.
 */
export const dynamic = "force-dynamic"; // asked at every call, and not while the site is built
export const maxDuration = 60; // seconds, which every Vercel plan allows

const WHOLE_MS = 55_000; // a start takes about 40 seconds, and the request is held until then
const PAUSE_MS = 5_000;
const OPENS = 4; // the hour, New York time, from which the backend keeps itself awake

const newYorkHour = (at: number) => Number(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hourCycle: "h23", hour: "numeric" }).format(at));

export async function GET(request: Request): Promise<Response> {
  const began = Date.now();
  // In winter the jobs of 8:00 UTC come before it: the backend would only fall asleep again. A call by hand is answered at any hour.
  if (request.headers.get("user-agent")?.startsWith("vercel-cron/") && newYorkHour(began) < OPENS) {
    return Response.json({ skipped: `before ${OPENS}:00 in New York` });
  }
  const left = () => WHOLE_MS - (Date.now() - began);
  const url = new URL("/health", process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").toString();
  const refused: string[] = []; // each reason once, in order: the last is often only that the time was over
  while (left() > 0) {
    let why = "failed";
    try {
      const answer = await fetch(url, { cache: "no-store", headers: { "User-Agent": "mse-wake/1.0" }, signal: AbortSignal.timeout(left()) });
      if (answer.ok) {
        const seconds = Math.round((Date.now() - began) / 1000);
        return Response.json({ awake: true, seconds, ...(refused.length > 0 ? { after: refused.join(", then ") } : {}) });
      }
      // Render says in this header why a sleeping service did not answer ("hibernate-wake-error", "hibernate-rate-limited").
      why = `HTTP ${answer.status} ${answer.headers.get("x-render-routing") ?? ""}`.trim();
    } catch (e) {
      if (e instanceof Error) why = e.name;
    }
    if (!refused.includes(why)) refused.push(why);
    await new Promise((done) => setTimeout(done, Math.min(PAUSE_MS, Math.max(left(), 0))));
  }
  const error = refused.join(", then ");
  console.error(`The backend did not wake: ${error}`); // for Vercel's log, which keeps no answers
  return Response.json({ awake: false, error }, { status: 503 });
}
