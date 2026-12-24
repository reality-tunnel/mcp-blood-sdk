// Webhooks to endpoints that work, stall, fail, hang up or are gone, in any mix, while subscriptions
// come and go, change their secret and are told of gaps. Every event is tried at least once, and again
// only if it was not accepted, after a pause, and no more often than the policy says. Every delivery is
// signed with the secret of its subscription. The cursor in it never passes an event that is still on
// its way: whoever starts again from there misses nothing.
//
// Run with MCP_TICK_MS=50. Which delivery is under way when an endpoint changes is up to the clock, so
// a failure may not replay every time.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { control, receiver, secretOf, subscribe, unsubscribe, type Delivery, type Mode } from "./receiver";
import { post } from "./rpc";
import { pause, startHttp } from "./server";

const SLOTS = 3, ATTEMPTS = 3, GAP = 40;
/** How long after the pause an event may still come, in ms. A busy disk can delay the durable store by a second. Tear ends a step after 10 s. */
const PATIENCE = 6000;
const MODES: Mode[] = ["ok", "slow", "fail", "cut", "gone"];
type Act = { op: "sub"; slot: number } | { op: "unsub"; slot: number } | { op: "rotate"; slot: number } | { op: "mode"; slot: number; mode: Mode } | { op: "gap"; slot: number } | { op: "settle" };

/** What became of one message. */
interface Sent { count: number; tries: number; last: number; done: boolean }
interface Sub {
  id: string; secret: string; ended: number; sent: Map<string, Sent>;
  /** Earlier secrets, and the second in which the server confirmed the next one. */
  old: { secret: string; until: number }[];
  /** The cursors handed out, and the events that were on their way then. */
  places: { cursor: string; owed: number[] }[];
  /** What each gap may have swallowed: counts after `from`, up to the cursor that its message names. */
  gaps: { from: number; cursor?: string; upto?: number }[];
}
interface App { server: Awaited<ReturnType<typeof startHttp>>; ends: Awaited<ReturnType<typeof receiver>>; subs: (Sub | undefined)[]; turns: Promise<unknown>[]; modes: Mode[]; n: number; top: number; problems: string[]; tally: Record<string, number> }
interface Snap { problems: string[]; tally: Record<string, number>; alive: boolean }

const url = (app: App, slot: number) => `${app.ends.base}/s${slot}`;

function take(app: App, d: Delivery) {
  const slot = Number(d.path.slice(2));
  const sub = app.subs[slot];
  const bad = (why: string) => app.problems.push(`slot ${slot}, ${d.id}, count ${d.body.data?.count}: ${why}`);
  const mode = app.modes[slot];
  if (!sub) { void d.answer("ok"); return; }
  if (sub.ended && d.at > sub.ended + 100) bad("sent after the subscription ended");
  if (sub.id && d.subscription !== sub.id) bad(`for subscription ${d.subscription}`);
  // The secret is picked just before the time is written, so by the server's own clock and not by when it arrives.
  if (!d.signed(sub.secret) && !sub.old.some((o) => d.stamp <= o.until + 1 && d.signed(o.secret))) bad("signed with another secret");
  if (d.body.type) {
    const gap = d.body.type === "gap" && sub.gaps.find((g) => g.cursor === undefined);
    if (gap) gap.cursor = d.body.cursor; void d.answer("ok"); return; }
  const count: number = d.body.data.count;
  app.top = Math.max(app.top, count);
  const known = sub.sent.get(d.id);
  if (!known && [...sub.sent.values()].some((m) => m.count === count)) bad("the same event under another id");
  const m = known ?? { count, tries: 0, last: 0, done: false };
  if (m.count !== count) bad(`this id was count ${m.count} before`);
  if (m.done) bad("sent again after it was settled");
  if (m.tries && d.at - m.last < GAP - 5) bad(`tried again after ${Math.round(d.at - m.last)} ms`);
  m.tries++;
  if (m.tries > ATTEMPTS) bad(`tried ${m.tries} times`);
  if (m.tries > 1) app.tally.retried = 1;
  sub.sent.set(d.id, m);
  sub.places.push({ cursor: d.body.cursor, owed: [...sub.sent.values()].filter((x) => x !== m && !x.done).map((x) => x.count) });
  const finish = () => {
    m.last = performance.now();
    if (mode === "ok" || mode === "slow" || mode === "gone" || m.tries >= ATTEMPTS) m.done = true;
    if (m.tries >= ATTEMPTS && (mode === "fail" || mode === "cut")) app.tally["given-up"] = 1;
  };
  // Settled the moment the answer leaves: only then can the server know.
  if (mode === "slow") { void d.answer(mode).then(finish); m.last = performance.now(); } else { finish(); void d.answer(mode); }
}

const newest = (s: Sub) => Math.max(0, ...[...s.sent.values()].map((m) => m.count));

/** Counts below `upto` that were never tried, though no gap covers them. */
async function untried(port: number, s: Sub, upto: number): Promise<number[]> {
  for (const g of s.gaps) {
    if (g.cursor === undefined || g.upto !== undefined) continue;
    // The first event after the gap says which was the last one in it.
    const r = await post(port, "events/poll", { name: "clock.tick", arguments: {}, cursor: g.cursor, maxEvents: 1 }, "clock.tick");
    const next = r.result?.events?.[0];
    if (next) g.upto = next.data.count - 1;
  }
  const seen = new Set([...s.sent.values()].map((m) => m.count));
  const out: number[] = [];
  for (let n = Math.min(...seen); n < upto; n++) if (!seen.has(n) && !s.gaps.some((g) => g.upto !== undefined && n > g.from && n <= g.upto)) out.push(n);
  return out;
}

/** Whether the server made every attempt at this event, some of which may have broken off before they got here. */
async function gaveUp(app: App, slot: number, s: Sub, count: number): Promise<boolean> {
  const [id, m] = [...s.sent].find(([, x]) => x.count === count)!;
  if (m.done) return false;
  const tool = "events_conformance_webhook_retry";
  const r = await post(app.server.port, "tools/call", { name: tool, arguments: { op: "status", url: url(app, slot), webhookId: id } }, tool);
  const fate = JSON.parse(r.result?.content?.[0]?.text ?? "{}");
  return fate.reason === "attempts" && fate.attempts === ATTEMPTS;
}

async function act(app: App, a: Act): Promise<string> {
  const { port } = app.server;
  if (a.op === "mode") { app.modes[a.slot] = a.mode; await pause(60); }
  const live = "slot" in a && app.subs[a.slot] && !app.subs[a.slot]!.ended;
  // The one before it in the same step may have done it already.
  if (a.op === "sub" && !live) {
    const secret = secretOf(app.n++);
    const sub: Sub = { id: "", secret, ended: 0, sent: new Map(), old: [], places: [], gaps: [] };
    app.subs[a.slot] = sub;
    const r = await subscribe(port, url(app, a.slot), secret);
    if (r.result) sub.id = r.result.id; else app.problems.push(`subscribe: ${JSON.stringify(r)}`);
  }
  const sub = "slot" in a && live ? app.subs[a.slot] : undefined;
  if (a.op === "rotate" && sub) {
    const old = { secret: sub.secret, until: Infinity };
    sub.old.push(old); sub.secret = secretOf(app.n++);
    const r = await subscribe(port, url(app, a.slot), sub.secret);
    old.until = Math.floor(Date.now() / 1000);
    if (r.result?.id !== sub.id) app.problems.push(`renewing: ${JSON.stringify(r)}`);
  }
  if (a.op === "unsub" && sub) {
    // Of two at the same moment, exactly one ends it, and the other is told that there is nothing to end.
    const both = await Promise.all([1, 2].map(() => unsubscribe(port, url(app, a.slot))));
    sub.ended = performance.now();
    const late = both.filter((r) => r.error?.code === -32023 && r.error.data?.kind === "subscription");
    if (late.length !== 1 || !both.some((r) => r.result)) app.problems.push(`unsubscribe: ${JSON.stringify(both)}`);
    // Nothing of it may still be on its way when the next one starts.
    await pause(150);
  }
  if (a.op === "gap" && sub) {
    // What was tried before is not in the gap.
    sub.gaps.push({ from: newest(sub) });
    await control(port, "webhook_gap", { id: sub.id });
    await pause(100);
  }
  if (a.op === "settle") {
    // Long enough for whatever is on its way to be tried as often as it can be.
    const upto = app.top;
    await pause(ATTEMPTS * (GAP + 100) + 150);
    const end = performance.now() + PATIENCE;
    for (const [slot, s] of app.subs.entries()) {
      if (!s || s.ended) continue;
      let missing = await untried(port, s, upto);
      while (missing.length && !s.ended && performance.now() < end) { await pause(20); missing = await untried(port, s, upto); }
      // Another action may have ended it meanwhile.
      if (s.ended) continue;
      for (const n of missing) app.problems.push(`slot ${slot}: count ${n} was never tried`);
      for (const p of s.places.filter((x) => x.owed.length).slice(-3)) {
        const r = await post(port, "events/poll", { name: "clock.tick", arguments: {}, cursor: p.cursor, maxEvents: 1000 }, "clock.tick");
        if (!r.result) { app.problems.push(`slot ${slot}: polling: ${JSON.stringify(r)}`); continue; }
        const after = r.result.events.map((e: any) => e.data.count);
        const missed: number[] = [];
        for (const n of p.owed) if (!after.includes(n) && !(await gaveUp(app, slot, s, n))) missed.push(n);
        if (missed.length) app.problems.push(`slot ${slot}: starting again from a cursor it was given misses ${missed}`);
        app.tally.resumed = 1;
      }
    }
  }
  return "";
}

const server = host<App, Act, string, Snap>({
  async open() {
    const app = { server: await startHttp(), subs: [], turns: Array(SLOTS).fill(Promise.resolve()), modes: Array(SLOTS).fill("ok"), n: 0, top: 0, problems: [], tally: {} } as unknown as App;
    app.ends = await receiver((d) => take(app, d));
    const { port } = app.server;
    await control(port, "allow_callback_origin", { origin: app.ends.base });
    for (let slot = 0; slot < SLOTS; slot++) await control(port, "webhook_retry", { op: "configure", url: url(app, slot), maxAttempts: ATTEMPTS, maxElapsedMs: 5000, retryGapMs: GAP });
    return app;
  },
  async act(app, a) {
    if (a.op === "mode" || a.op === "settle") return act(app, a);
    // Two calls about one subscription at the same moment may end either way, and both are right. So these
    // take turns, and overlap only with what happens to other subscriptions.
    const turn = app.turns[a.slot].then(() => act(app, a));
    app.turns[a.slot] = turn.catch(() => {});
    return turn;
  },
  observe: (app) => ({ problems: [...app.problems], tally: { ...app.tally }, alive: app.server.alive }),
  async close(app) {
    const code = await app.server.stop();
    app.ends.close();
    if (code !== 0) throw new Error(`the server ended with ${code}`);
  },
});

export default test<Act, { on: boolean[] }, { server: typeof server }>({
  id: "webhooks", maxSteps: 14, concurrency: 2, hosts: { server },
  state: () => ({ on: Array(SLOTS).fill(false) }),
  choices(w): Choice<Act>[] {
    const out: Choice<Act>[] = [choice<Act>({ op: "settle" }, 4)];
    for (let slot = 0; slot < SLOTS; slot++) {
      if (!w.state.on[slot]) { out.push(choice<Act>({ op: "sub", slot }, 8)); continue; }
      out.push(choice<Act>({ op: "unsub", slot }), choice<Act>({ op: "rotate", slot }, 2), choice<Act>({ op: "gap", slot }), ...MODES.map((mode) => choice<Act>({ op: "mode", slot, mode }, 2)));
    }
    return out;
  },
  act(w, a) {
    if (a.op === "sub") w.state.on[a.slot] = true;
    if (a.op === "unsub") w.state.on[a.slot] = false;
    w.hosts.server.send(a);
  },
  check(w) {
    const s = w.snapshots.server;
    assert(s.alive, "server-alive", "the server is gone");
    assert(s.problems.length === 0, "delivered-right", s.problems.slice(0, 5).join("; "));
    for (const k of Object.keys(s.tally)) w.collect(k);
  },
});
