// Readers that follow one event type by polling and by streaming, in any mix, and that reconnect,
// lose their place and are told of gaps while events keep coming. Whatever a reader does, it sees
// every event once and in order, unless the server says that something was skipped. Beside them,
// streams on a type that allows two at a time are opened and closed at once.
//
// The fixture numbers its events, which is what lets a reader see a hole. MCP_TICK_MS is how often
// the server emits, 1500 unless set.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { open, post, type Stream } from "./rpc";
import { pause, startHttp } from "./server";

type Act =
  | { op: "poll"; reader: number; max: number }
  | { op: "stream"; reader: number }
  | { op: "leave"; reader: number }
  | { op: "forget"; reader: number }
  | { op: "gap" }
  | { op: "cap"; n: number; many: number }
  | { op: "uncap"; n: number }
  | { op: "wait" };

/** What a reader saw: counts, and "gap" where it was told, or chose, to start somewhere new. */
type Seen = number | "gap";
interface Reader { every: number; cursor: string | null; seen: Seen[]; stream?: Stream; taken: number; lost: boolean; wrong: string }
interface Capped { stream: Stream; opened: number; closed: number }
interface App { server: Awaited<ReturnType<typeof startHttp>>; readers: Reader[]; capped: Capped[]; refused: string }
interface Snap { readers: { every: number; seen: Seen[]; wrong: string; streaming: boolean }[]; live: number; refused: string; alive: boolean }
interface State { n: number }

const TICK = Number(process.env.MCP_TICK_MS ?? 1500);
const EVERY = [1, 1, 2];
const LIMIT = 2;
const NAME = "clock.tick";

/** Takes in what a reader's stream has brought since the last look. */
const drain = (r: Reader) => {
  const s = r.stream;
  if (!s) return;
  for (; r.taken < s.got.length; r.taken++) {
    const m = s.got[r.taken];
    if (m.error) { r.wrong ||= `stream refused: ${JSON.stringify(m.error)}`; continue; }
    const p = m.params ?? {};
    if (m.method === "notifications/events/active") {
      if (p.truncated) r.seen.push("gap");
      else if (r.lost) r.wrong ||= "an unknown cursor was accepted by a stream without truncated";
      r.lost = false;
    } else if (m.method === "notifications/events/event") r.seen.push(p.data.count);
    else if (m.method === "notifications/events/terminated" || m.method === "notifications/events/error") r.wrong ||= JSON.stringify(m);
    else if (m.method !== "notifications/events/heartbeat") continue;
    if (typeof p.cursor !== "string") r.wrong ||= `no cursor in ${JSON.stringify(m)}`;
    else r.cursor = p.cursor;
  }
};

const live = (c: Capped) => !c.closed && !c.stream.over && c.stream.got.some((m) => m.method === "notifications/events/active");

const server = host<App, Act, string, Snap>({
  async open() {
    const readers = EVERY.map((every): Reader => ({ every, cursor: null, seen: [], taken: 0, lost: false, wrong: "" }));
    return { server: await startHttp(), readers, capped: [], refused: "" };
  },
  async act(app, a) {
    const { port } = app.server;
    if (a.op === "wait") await pause(TICK * 0.7);
    if (a.op === "gap") await post(port, "tools/call", { name: "events_conformance_yield_gap", arguments: { name: NAME } }, "events_conformance_yield_gap");
    if (a.op === "cap") {
      if (a.many > 1) {
        // A client that lost its connections makes them all again at the same moment.
        for (const c of app.capped) if (c && !c.closed) { c.stream.close(); c.closed = performance.now(); }
        await pause(400);
      }
      await Promise.all(Array.from({ length: a.many }, async (_, k) => {
        const c: Capped = { stream: open(port, "events/stream", { name: "capped.tick", arguments: {}, heartbeatMs: 1000 }, "capped.tick"), opened: performance.now(), closed: 0 };
        app.capped[a.n + k] = c;
        for (let i = 0; i < 200 && c.stream.got.length === 0; i++) await pause(5);
        const error = c.stream.got[0]?.error;
        if (!error) return;
        // Room that a stream leaves is only free once the server has seen it go.
        const at = performance.now();
        const taking = app.capped.filter((o) => o && o !== c && o.opened < at && (!o.closed || o.closed > at - 3000) && !o.stream.got[0]?.error);
        if (taking.length < LIMIT || error.code !== -32025) app.refused ||= `stream ${a.n + k} was refused with ${taking.length} others: ${JSON.stringify(error)}`;
      }));
    }
    if (a.op === "uncap" && app.capped[a.n]) {
      app.capped[a.n]!.stream.close();
      app.capped[a.n]!.closed ||= performance.now();
    }
    if (a.op === "cap" || a.op === "uncap" || a.op === "gap" || a.op === "wait") return "";
    const r = app.readers[a.reader]!;
    // A poll of this reader is under way, and whatever comes next waits for it, as in a client.
    if (r.cursor === "busy") return "";
    drain(r);
    if (a.op === "forget") {
      // A stream that is open has its place already, and would not notice.
      if (r.stream) return "";
      r.cursor = "nowhere.1";
      r.lost = true;
    } else if (a.op === "leave") {
      r.stream?.close();
      r.stream = undefined;
    } else if (a.op === "stream") {
      if (r.stream) return "";
      if (r.cursor === null) r.seen.push("gap");
      r.taken = 0;
      r.stream = open(port, "events/stream", { name: NAME, arguments: { every: r.every }, cursor: r.cursor, heartbeatMs: 1000 }, NAME);
    } else if (!r.stream) {
      const from = r.cursor;
      r.cursor = "busy";
      const p = await post(port, "events/poll", { name: NAME, arguments: { every: r.every }, cursor: from, maxEvents: a.max }, NAME);
      if (p.error || typeof p.result.cursor !== "string") { r.wrong ||= `poll: ${JSON.stringify(p)}`; r.cursor = from; return ""; }
      if (p.result.truncated || from === null) r.seen.push("gap");
      else if (r.lost) r.wrong ||= "an unknown cursor was accepted by a poll without truncated";
      r.lost = false;
      if (p.result.events.length > a.max) r.wrong ||= `asked for ${a.max} events, got ${p.result.events.length}`;
      for (const e of p.result.events) r.seen.push(e.data.count);
      r.cursor = p.result.cursor;
    }
    return "";
  },
  observe(app) {
    for (const r of app.readers) drain(r);
    return {
      readers: app.readers.map((r) => ({ every: r.every, seen: [...r.seen], wrong: r.wrong, streaming: !!r.stream })),
      live: app.capped.filter((c) => c && live(c)).length, refused: app.refused, alive: app.server.alive,
    };
  },
  async close(app) {
    for (const r of app.readers) r.stream?.close();
    for (const c of app.capped) c?.stream.close();
    const code = await app.server.stop();
    if (code !== 0) throw new Error(`the server ended with ${code}`);
  },
});

export default test<Act, State, { server: typeof server }>({
  id: "events", maxSteps: 16, concurrency: 3, hosts: { server },
  state: () => ({ n: 0 }),
  choices(w): Choice<Act>[] {
    const out: Choice<Act>[] = [choice<Act>({ op: "wait" }, 6), choice<Act>({ op: "gap" }), choice<Act>({ op: "cap", n: 0, many: 1 }, 3), choice<Act>({ op: "cap", n: 0, many: 6 }, 2)];
    for (let n = 0; n < w.state.n; n++) out.push(choice<Act>({ op: "uncap", n }));
    EVERY.forEach((_, reader) => {
      out.push(
        choice<Act>({ op: "poll", reader, max: 1 }, 2), choice<Act>({ op: "poll", reader, max: 100 }, 2),
        choice<Act>({ op: "stream", reader }, 2), choice<Act>({ op: "leave", reader }, 2), choice<Act>({ op: "forget", reader }),
      );
    });
    return out;
  },
  act(w, a) {
    // Numbered here, because the actions of one round are drawn from the same list.
    if (a.op !== "cap") return w.hosts.server.send(a);
    w.hosts.server.send({ ...a, n: w.state.n });
    w.state.n += a.many;
  },
  check(w) {
    const { readers, live, refused, alive } = w.snapshots.server;
    assert(alive, "server-alive", "the server is gone");
    assert(live <= LIMIT, "limit-held", `${live} streams at once on a type that allows ${LIMIT}`);
    assert(!refused, "room-is-given", refused);
    readers.forEach((r, i) => {
      assert(!r.wrong, "reader-served", `reader ${i}: ${r.wrong}`);
      r.seen.forEach((now, k) => {
        const before = r.seen[k - 1];
        if (now === "gap") return;
        assert(now % r.every === 0, "only-what-was-asked", `reader ${i} wants every ${r.every}, saw ${r.seen}`);
        if (typeof before === "number") {
          assert(now > before, "nothing-repeated", `reader ${i} saw ${r.seen}`);
          assert(now === before + r.every, "nothing-lost", `reader ${i} saw ${r.seen}`);
          w.collect(r.streaming ? "streamed" : "polled");
        }
      });
    });
  },
});
