// Several requests on one HTTP connection, written in one piece or cut anywhere, on connections that
// come and go. Each request gets exactly one answer, in the order asked, and once every client has
// left the server holds no socket but the one it listens on. (Workers, each with a poller of its own,
// and the runtime's threads come and go with the load, so those counts say nothing by themselves.)
import { execFileSync } from "node:child_process";
import { connect, type Socket } from "node:net";
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { call, pause, request, Responses, startHttp, until } from "./server";

// A client that closes only its sending side counts as gone, because that is how HTTP clients cancel.
// So the model does not do that.
type Kind = "fast" | "slow" | "wait" | "twice" | "bad" | "chunked" | "big";
const KINDS: Kind[] = ["fast", "slow", "wait", "twice", "bad", "chunked", "big"];
type Act =
  | { op: "send"; conn: number; ids: string[]; kinds: Kind[]; cut: number }
  | { op: "drop"; conn: number }
  | { op: "settle" }
  | { op: "leave" };

interface Line { sent: string[]; open: boolean }
interface State { n: number; lines: Line[]; settled: boolean; left: boolean }
interface Snap { got: string[][]; alive: boolean; extra: number | null }

const CONNS = 3;
const token = { progressToken: "p" };

function message(port: number, id: string, kind: Kind): Buffer {
  const m = kind === "slow" ? call(id, "test_tool_with_progress", {}, token)
    : kind === "wait" ? call(id, "wait_for", { ms: 25 })
    : kind === "twice" ? call(id, "wait_twice", { ms: 10 }, token)
    : call(id, "test_simple_text", kind === "big" ? { pad: "x".repeat(300_000) } : {});
  const whole = request(port, m);
  if (kind === "chunked") {
    // The same request with its body in pieces of 1 to 64 bytes, one of them with an extension.
    const end = whole.indexOf("\r\n\r\n") + 4;
    const head = whole.subarray(0, end).toString().replace(/Content-Length: \d+/, "Transfer-Encoding: chunked");
    const parts = [Buffer.from(head)];
    for (let at = end, size = 1; at < whole.length; at += size, size = (size * 5) % 64 + 1) {
      const piece = whole.subarray(at, at + size);
      parts.push(Buffer.from(piece.length.toString(16) + (size === 6 ? ";x=y" : "") + "\r\n"), piece, Buffer.from("\r\n"));
    }
    return Buffer.concat([...parts, Buffer.from("0\r\n\r\n")]);
  }
  // A body that is not JSON is refused, and the next request still gets its turn.
  return kind === "bad" ? Buffer.concat([whole.subarray(0, whole.length - 1), Buffer.from("]")]) : whole;
}

/** The TCP sockets the server holds, its listener among them. */
function socketsOf(pid: number): number {
  // lsof ends with 1 when it lists nothing.
  try { return execFileSync("lsof", ["-a", "-n", "-P", "-p", String(pid), "-i", "TCP"], { timeout: 5000 }).toString().trim().split("\n").length - 1; } catch { return 0; }
}

async function start() {
  const s = await startHttp();
  const sockets: (Socket | null)[] = Array(CONNS).fill(null);
  const got: string[][] = Array.from({ length: CONNS }, () => []);
  return { s, sockets, got, asked: Array(CONNS).fill(0) as number[], base: socketsOf(s.pid), extra: null as Snap["extra"] };
}
type Live = Awaited<ReturnType<typeof start>>;

const server = host<Live, Act, string, Snap>({
  open: start,
  async act(l, a) {
    l.extra = null;
    if (a.op === "send") {
      let c = l.sockets[a.conn];
      if (!c) {
        const mine = l.got[a.conn] = [] as string[];
        l.asked[a.conn] = 0;
        c = l.sockets[a.conn] = connect({ port: l.s.port, host: "127.0.0.1", allowHalfOpen: true });
        const r = new Responses((m) => { if ("result" in m || "error" in m) mine.push(m.id === undefined ? "none" : String(m.id)); });
        c.on("data", (d) => r.feed(d));
        c.on("error", () => {});
      }
      l.asked[a.conn] += a.ids.length;
      const bytes = Buffer.concat(a.ids.map((id, i) => message(l.s.port, id, a.kinds[i])));
      const at = Math.min(a.cut, bytes.length);
      if (at > 0) c.write(bytes.subarray(0, at));
      if (at > 0 && at < bytes.length) await pause(4);
      if (at < bytes.length) c.write(bytes.subarray(at));
      await pause(8);
    } else if (a.op === "half") {
      l.sockets[a.conn]?.end();
      await pause(8);
    } else if (a.op === "drop") {
      l.sockets[a.conn]?.destroy();
      l.sockets[a.conn] = null;
      await pause(8);
    } else if (a.op === "settle") {
      await until(() => l.sockets.every((c, i) => !c || l.got[i].length >= l.asked[i]), 30_000);
      await pause(30);
    } else {
      for (let i = 0; i < CONNS; i++) { l.sockets[i]?.destroy(); l.sockets[i] = null; }
      let now = socketsOf(l.s.pid);
      for (let i = 0; i < 30 && now !== l.base; i++) { await pause(100); now = socketsOf(l.s.pid); }
      l.extra = now - l.base;
    }
    return "";
  },
  observe: (l) => ({ got: l.got.map((g) => [...g]), alive: l.s.alive, extra: l.extra }),
  async close(l) {
    for (const c of l.sockets) c?.destroy();
    const code = await l.s.stop();
    if (code !== 0) throw new Error(`the server ended with ${code}`);
  },
});

export default test<Act, State, { server: typeof server }>({
  id: "connections", maxSteps: 12, hosts: { server },
  state: () => ({ n: 0, lines: Array.from({ length: CONNS }, () => ({ sent: [], open: false })), settled: false, left: false }),
  choices(w): Choice<Act>[] {
    const n = w.state.n;
    const kinds = (seed: number, many: number) => Array.from({ length: many }, (_, i) => KINDS[(seed * 7 + i * 3 + (seed >> 2) * i) % KINDS.length]);
    const out: Choice<Act>[] = [];
    for (let conn = 0; conn < CONNS; conn++) {
      for (const many of [1, 2, 3, 5]) {
        for (const cut of [0, 1 + ((n * 37) % 250), 300 + ((n * 53) % 400), 700 + ((n * 131) % 900)]) {
          out.push(choice<Act>({ op: "send", conn, ids: Array.from({ length: many }, (_, i) => `r${n}x${i}`), kinds: kinds(n + conn + many + cut, many), cut }));
        }
      }
      if (w.state.lines[conn].open) out.push(choice<Act>({ op: "drop", conn }, 4));
    }
    out.push(choice<Act>({ op: "settle" }, 8), choice<Act>({ op: "leave" }, 5));
    return out;
  },
  act(w, a) {
    const s = w.state;
    s.settled = a.op === "settle";
    s.left = a.op === "leave";
    if (a.op === "send") {
      const line = s.lines[a.conn];
      if (!line.open) { line.open = true; line.sent = []; }
      line.sent.push(...a.ids.map((id, i) => (a.kinds[i] === "bad" ? "none" : id)));
    }
    if (a.op === "drop") s.lines[a.conn].open = false;
    if (a.op === "leave") for (const line of s.lines) line.open = false;
    s.n += 1;
    w.hosts.server.send(a);
  },
  check(w) {
    const { got, alive, extra } = w.snapshots.server;
    assert(alive, "server-alive", "the server is gone");
    w.state.lines.forEach((line, i) => {
      if (!line.open) return;
      const g = got[i] ?? [];
      assert(JSON.stringify(g) === JSON.stringify(line.sent.slice(0, g.length)), "answers-in-order", `connection ${i} asked ${line.sent} and got ${g}`);
      if (w.state.settled) assert(g.length === line.sent.length, "every-answer", `connection ${i} asked ${line.sent} and got ${g}`);
    });
    if (w.state.left && extra !== null) assert(extra === 0, "sockets-return", `${extra} more sockets than at the start`);
  },
});
