// Runs the real conformance server, and speaks to it over HTTP or stdio.
import { spawn, type ChildProcess } from "node:child_process";
import { connect, createServer, type Socket } from "node:net";
import { fileURLToPath } from "node:url";

const SERVER = process.env.MCP_SERVER ?? fileURLToPath(new URL("../../build/conformance-server", import.meta.url));
const META = {
  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
  "io.modelcontextprotocol/clientCapabilities": {},
};

export const pause = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** Waits until `ok`, or gives up after `ms`. */
export async function until(ok: () => boolean, ms: number): Promise<boolean> {
  for (const end = performance.now() + ms; performance.now() < end; await pause(2)) if (ok()) return true;
  return ok();
}

export const call = (id: string, name: string, args: object, meta: object = {}) => ({
  jsonrpc: "2.0", id, method: "tools/call", params: { name, arguments: args, _meta: { ...META, ...meta } },
});
export type Message = ReturnType<typeof call>;

export interface Server {
  /** Sends a request whose answer will be in `answers`. */
  ask(m: Message): void;
  /** Gives a request up, the way its transport does. */
  cancel(id: string): void;
  readonly answers: Map<string, any[]>;
  readonly alive: boolean;
  /** Resolves to the exit code. */
  stop(): Promise<number | null>;
}

export const said = (answer: any): string => answer.result?.content?.[0]?.text ?? JSON.stringify(answer.error);

const freePort = () => new Promise<number>((done) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const { port } = s.address() as { port: number };
    s.close(() => done(port));
  });
});

export const ended = (p: ChildProcess) => new Promise<number | null>((done) => (p.exitCode !== null || p.signalCode !== null ? done(p.exitCode) : p.once("exit", (code) => done(code))));

export function request(port: number, m: Message): Buffer {
  const body = Buffer.from(JSON.stringify(m));
  return Buffer.concat([Buffer.from(
    `POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\n` +
    `MCP-Protocol-Version: 2026-07-28\r\nMcp-Method: ${m.method}\r\nMcp-Name: ${m.params.name}\r\nContent-Length: ${body.length}\r\n\r\n`), body]);
}

/** Takes the messages out of a stream of HTTP responses, plain or `text/event-stream`. */
export class Responses {
  private data = Buffer.alloc(0);
  private chunks: Buffer | null = null;
  constructor(private readonly got: (m: any) => void) {}

  feed(more: Buffer) {
    this.data = Buffer.concat([this.data, more]);
    while (this.step());
  }

  private step(): boolean {
    if (this.chunks) {
      const nl = this.data.indexOf("\r\n");
      if (nl < 0) return false;
      const size = parseInt(this.data.subarray(0, nl).toString(), 16);
      if (Number.isNaN(size)) throw new Error("bad chunk: " + this.data.subarray(0, 60));
      if (this.data.length < nl + 4 + size) return false;
      this.chunks = Buffer.concat([this.chunks, this.data.subarray(nl + 2, nl + 2 + size)]);
      this.data = this.data.subarray(nl + 4 + size);
      if (size === 0) {
        for (const e of this.chunks.toString().split("\n\n")) for (const l of e.split("\n")) if (l.startsWith("data: ")) this.got(JSON.parse(l.slice(6)));
        this.chunks = null;
      }
      return true;
    }
    const end = this.data.indexOf("\r\n\r\n");
    if (end < 0) return false;
    const head = this.data.subarray(0, end).toString().toLowerCase();
    if (!head.startsWith("http/1.1 ")) throw new Error("not a response: " + head.slice(0, 60));
    if (head.includes("transfer-encoding: chunked")) {
      this.chunks = Buffer.alloc(0);
      this.data = this.data.subarray(end + 4);
      return true;
    }
    const size = Number(/content-length: (\d+)/.exec(head)?.[1] ?? 0);
    if (this.data.length < end + 4 + size) return false;
    if (size) this.got(JSON.parse(this.data.subarray(end + 4, end + 4 + size).toString()));
    this.data = this.data.subarray(end + 4 + size);
    return true;
  }
}

export async function startHttp(): Promise<Server & { port: number; pid: number }> {
  const port = await freePort();
  const p = spawn(SERVER, [String(port)], { stdio: ["ignore", "ignore", "pipe"] });
  await new Promise((r) => p.stderr!.once("data", r));
  const answers = new Map<string, any[]>();
  const sockets = new Map<string, Socket>();
  const open = () => new Promise<Socket>((done, fail) => { const s = connect(port, "127.0.0.1", () => done(s)); s.once("error", fail); });
  for (let i = 0; ; i++) {
    try { (await open()).destroy(); break; } catch (e) { if (i > 100) throw e; await pause(5); }
  }
  return {
    port, pid: p.pid!, answers,
    get alive() { return p.exitCode === null && p.signalCode === null; },
    ask(m) {
      const s = connect(port, "127.0.0.1");
      const r = new Responses((a) => { if (a.id !== undefined) answers.set(m.id, [...(answers.get(m.id) ?? []), a]); });
      s.on("data", (d) => r.feed(d));
      s.on("error", () => {});
      s.write(request(port, m));
      sockets.set(m.id, s);
    },
    cancel(id) { sockets.get(id)?.destroy(); },
    async stop() {
      // Calls that still wait would hold the server up.
      for (const s of sockets.values()) s.destroy();
      await pause(15);
      p.kill("SIGTERM");
      return await ended(p);
    },
  };
}

export async function startStdio(): Promise<Server> {
  const p = spawn(SERVER, ["--stdio"], { stdio: ["pipe", "pipe", "ignore"] });
  const answers = new Map<string, any[]>();
  let rest = "";
  p.stdout!.on("data", (d) => {
    const lines = (rest + d).split("\n");
    rest = lines.pop()!;
    for (const l of lines) { const m = JSON.parse(l); if (m.id !== undefined) answers.set(m.id, [...(answers.get(m.id) ?? []), m]); }
  });
  p.stdin!.on("error", () => {});
  const send = (m: object) => p.stdin!.write(JSON.stringify(m) + "\n");
  const asked = new Set<string>();
  const cancel = (id: string) => send({ jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id } });
  return {
    answers,
    get alive() { return p.exitCode === null && p.signalCode === null; },
    ask(m) { asked.add(m.id); send(m); },
    cancel,
    stop() {
      for (const id of asked) if (!answers.has(id)) cancel(id);
      p.stdin!.end();
      return ended(p);
    },
  };
}
