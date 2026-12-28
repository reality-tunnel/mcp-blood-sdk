// Several connections, each with several requests under way: quick ones, slow ones, waiting ones and
// ones that stream progress, sent whole or in pieces, by clients that may leave at any time. Every
// request on a connection that stays gets exactly one answer, its own, in the order they were sent.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { connect, type Socket } from "node:net";
import { call, pause, request, Responses, said, startHttp, until, type Message } from "./server";

const KINDS = ["quick", "block", "wait", "progress"] as const;
type Kind = (typeof KINDS)[number];
type Act = { op: "send"; conn: number; id: string; kind: Kind; cut: number } | { op: "leave"; conn: number } | { op: "drain"; conn: number };

interface Line { asked: string[]; got: string[]; texts: Record<string, string>; progress: Record<string, number>; closed: boolean; broken: string }
interface Conn extends Line { socket: Socket; queue: Promise<void> }
interface App { server: Awaited<ReturnType<typeof startHttp>>; conns: (Conn | null)[] }
interface Snap { conns: (Line | null)[]; alive: boolean; fine: boolean }
interface State { n: number; round: number; drained: number; touched: number[] }

const CONNS = 3;

const message = (id: string, kind: Kind): Message => {
  if (kind === "quick") return call(id, "greet", { name: id });
  if (kind === "block") return call(id, "slow_compute", { seconds: 0, label: id });
  if (kind === "wait") return call(id, "wait_twice", { ms: 5 });
  return call(id, "test_tool_with_progress", {}, { progressToken: id });
};
const wanted = (id: string, kind: Kind) => ({ quick: `Hello, ${id}!`, block: `Computed ${id}`, wait: "two", progress: "Progress complete" })[kind];
const kindOf = (id: string) => KINDS[Number(id.split("-")[1])]!;

const open = (port: number): Conn => {
  const c: Conn = { socket: connect(port, "127.0.0.1"), queue: Promise.resolve(), asked: [], got: [], texts: {}, progress: {}, closed: false, broken: "" };
  const r = new Responses((m) => {
    if (m.id !== undefined) { c.got.push(m.id); c.texts[m.id] = said(m); }
    else if (m.method === "notifications/progress") c.progress[m.params.progressToken] = (c.progress[m.params.progressToken] ?? 0) + 1;
  });
  c.socket.on("data", (d) => { try { r.feed(d); } catch (e) { c.broken = String(e); } });
  c.socket.on("error", () => {});
  c.socket.on("close", () => { c.closed = true; });
  c.socket.setNoDelay(true);
  return c;
};

const server = host<App, Act, string, Snap>({
  async open() { return { server: await startHttp(), conns: Array(CONNS).fill(null) }; },
  async act(app, a) {
    if (a.op === "leave") {
      app.conns[a.conn]?.socket.destroy();
      app.conns[a.conn] = null;
      return "";
    }
    if (a.op === "drain") {
      const c = app.conns[a.conn];
      if (c) await until(() => c.got.length >= c.asked.length || c.closed, 30_000);
      await pause(3);
      return "";
    }
    const c = (app.conns[a.conn] ??= open(app.server.port));
    c.asked.push(a.id);
    const bytes = request(app.server.port, message(a.id, a.kind));
    const at = Math.floor((bytes.length * a.cut) / 4);
    // Pieces of two requests must not mix, even when both are sent at once.
    c.queue = c.queue.then(async () => {
      c.socket.write(bytes.subarray(0, at));
      if (at < bytes.length) { await pause(4); c.socket.write(bytes.subarray(at)); }
    });
    await c.queue;
    return "";
  },
  async observe(app) {
    // Whatever the others do, a new client is served at once.
    const id = `probe${performance.now()}`;
    app.server.ask(call(id, "greet", { name: "p" }));
    const fine = await until(() => app.server.answers.has(id), 30_000);
    app.server.cancel(id);
    const conns = app.conns.map((c) => c && { asked: [...c.asked], got: [...c.got], texts: { ...c.texts }, progress: { ...c.progress }, closed: c.closed, broken: c.broken });
    return { conns, alive: app.server.alive, fine };
  },
  async close(app) {
    for (const c of app.conns) c?.socket.destroy();
    const code = await app.server.stop();
    if (code !== 0) throw new Error(`the server ended with ${code}`);
  },
});

export default test<Act, State, { server: typeof server }>({
  id: "exchange", maxSteps: 12, concurrency: 3, hosts: { server },
  state: () => ({ n: 0, round: -1, drained: -1, touched: [] }),
  choices(w): Choice<Act>[] {
    const out: Choice<Act>[] = [];
    for (let conn = 0; conn < CONNS; conn++) {
      for (let k = 0; k < KINDS.length; k++) {
        for (const cut of [4, 1, 3]) out.push(choice<Act>({ op: "send", conn, id: `m-${k}`, kind: KINDS[k]!, cut }, cut === 4 ? 3 : 1));
      }
      if (w.snapshots.server.conns[conn]) out.push(choice<Act>({ op: "leave", conn }, 2), choice<Act>({ op: "drain", conn }, 3));
    }
    return out;
  },
  act(w, a) {
    // Actions of a round overlap, so only a round that did nothing else to the connection counts.
    if (w.step !== w.state.round) { w.state.round = w.step; w.state.drained = -1; w.state.touched = []; }
    if (a.op === "drain") w.state.drained = a.conn; else w.state.touched.push(a.conn);
    if (w.state.touched.includes(w.state.drained)) w.state.drained = -1;
    // Numbered here, because actions of one round are drawn from the same list.
    if (a.op === "send") w.hosts.server.send({ ...a, id: `${a.id}-${w.state.n++}` });
    else w.hosts.server.send(a);
  },
  check(w) {
    const { conns, alive, fine } = w.snapshots.server;
    assert(alive, "server-alive", "the server is gone");
    assert(fine, "newcomers-served", "a new client got no answer");
    conns.forEach((c, i) => {
      if (!c) return;
      assert(!c.broken, "well-formed", c.broken);
      assert(!c.closed, "stays-open", `connection ${i} was closed`);
      assert(c.got.every((id, k) => id === c.asked[k]), "in-order", `asked ${c.asked}, got ${c.got}`);
      for (const id of c.got) {
        assert(c.texts[id] === wanted(id, kindOf(id)), "own-answer", `${id}: ${c.texts[id]}`);
        if (kindOf(id) === "progress") assert(c.progress[id] === 3, "all-progress", `${id}: ${c.progress[id]}`);
      }
      if (w.state.drained === i) assert(c.got.length === c.asked.length, "all-answered", `asked ${c.asked}, got ${c.got}`);
      if (c.asked.length > 1) w.collect("pipelined");
    });
  },
});
