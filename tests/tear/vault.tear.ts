// Four real clients, two for each of two servers, that keep their logins in one file. Tokens run
// out while they call, so they refresh and save at once, and some are killed partway and started
// again. The file can always be read and stays private, every call of a program that lives gets its
// own answer, no token or registration reaches the other server, no refresh token is shown twice,
// the user is asked again only if a kill may have lost the answer to a refresh, and when all is
// quiet the file holds each server's newest tokens.
//
// When a program is killed is up to the clock, so a failure that needs a kill at the right moment
// may not replay every time. Those that need none do, as long as the same requests overlap.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { spawn, type ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { ended, pause, until } from "./server";

const CLIENT = process.env.MCP_CLIENT ?? fileURLToPath(new URL("../../build/conformance-client", import.meta.url));
const SERVERS = ["A", "B"];
const PROGRAMS = 4;
/// How long a program may take from looking into the vault to showing what it found. A refresh token
/// shown again within that of its successor being saved is the known race of two programs, and later
/// it is a program that did not look at what the other saved.
const AT_ONCE = 100;

type Act = { op: "call"; id: string; slot: number } | { op: "expire"; server: number } | { op: "kill"; slot: number; after: number } | { op: "settle" };
interface Snap {
  ended: Record<string, string>; pending: string[]; problems: string[]; warnings: string[];
  servers: { name: string; visits: number; needed: number; reused: number; raced: number; trace: string[]; loose: boolean; refresh: string; kept: string }[];
}

/** An MCP server and its authorization server. Its tokens and its client id carry its name. */
class Fake {
  server!: Server; base = ""; n = 0;
  access = ""; refresh = ""; challenge = "";
  visits = 0; needed = 0; reused = 0; foreign: string[] = [];
  /** The user has to be asked. */
  wants = true;
  /** A program was killed, perhaps with the only copy of a new refresh token on its way to it. */
  loose = false;
  /** Two programs showed one refresh token at the same moment. */
  raced = 0;
  /** The refresh tokens that were shown, and what each was exchanged for. */
  private heirs = new Map<string, string>();
  /** Those shown in vain since the last kill, which may have come before the vault could be told. */
  tripped = new Set<string>();
  /** How many visits have not led to tokens yet, and the refresh token that the last one led to. */
  private signing = 0; private signed = "";
  /** When each refresh token was first seen in the vault. */
  saved = new Map<string, number>();
  /** What was asked and shown, and the status it got, for the report of a failure. */
  trace: string[] = [];
  constructor(readonly name: string) {}

  async start() {
    this.server = createServer((q, s) => void this.handle(q, s)).listen(0, "127.0.0.1");
    await new Promise((r) => this.server.once("listening", r));
    this.base = `http://127.0.0.1:${(this.server.address() as { port: number }).port}`;
  }

  private grant() { this.n++; this.access = `${this.name}-a${this.n}`; this.refresh = `${this.name}-r${this.n}`; return { access_token: this.access, token_type: "Bearer", refresh_token: this.refresh }; }
  private mine(what: string, value: string) { if (value && !value.startsWith(this.name + "-")) this.foreign.push(`${this.name} was shown the ${what} ${value}`); }

  private async handle(q: IncomingMessage, s: ServerResponse) {
    let body = "";
    for await (const d of q) body += d;
    // Long enough for others to arrive meanwhile.
    await pause(2);
    const send = (status: number, value: unknown, head: Record<string, string> = {}) => s.writeHead(status, { "Content-Type": "application/json", ...head }).end(JSON.stringify(value));
    const url = new URL(q.url!, this.base);
    const auth = q.headers.authorization ?? "";
    s.once("finish", () => { if (!url.pathname.startsWith("/.well-known")) this.trace.push(`${url.pathname.slice(1)} ${auth.slice(7) || new URLSearchParams(body).get("refresh_token") || ""} ${s.statusCode}`); });
    if (auth.startsWith("Bearer ")) this.mine("token", auth.slice(7));
    switch (url.pathname) {
      case "/.well-known/oauth-protected-resource/mcp":
        return send(200, { resource: this.base + "/mcp", authorization_servers: [this.base], scopes_supported: ["use"] });
      case "/.well-known/oauth-authorization-server":
        return send(200, {
          issuer: this.base, authorization_endpoint: this.base + "/authorize", token_endpoint: this.base + "/token", registration_endpoint: this.base + "/register",
          code_challenge_methods_supported: ["S256"], authorization_response_iss_parameter_supported: true,
        });
      case "/register": return send(201, { client_id: `${this.name}-me` });
      case "/authorize": {
        this.visits++;
        if (this.wants) { this.needed++; this.wants = false; }
        else {
          // Another program is signing in, or has not had the time to save what it got: the same race.
          const saved = this.signing ? undefined : this.saved.get(this.signed);
          if (saved === undefined || performance.now() - saved < AT_ONCE) this.raced++;
        }
        this.signing++;
        this.mine("client id", url.searchParams.get("client_id") ?? "");
        this.challenge = url.searchParams.get("code_challenge")!;
        const to = new URL(url.searchParams.get("redirect_uri")!);
        to.searchParams.set("state", url.searchParams.get("state")!);
        to.searchParams.set("iss", this.base);
        to.searchParams.set("code", "c");
        return s.writeHead(302, { Location: to.href }).end();
      }
      case "/token": {
        const f = new URLSearchParams(body);
        this.mine("client id", f.get("client_id") ?? "");
        if (f.get("grant_type") === "refresh_token") {
          const r = f.get("refresh_token")!;
          this.mine("refresh token", r);
          if (this.heirs.has(r)) {
            const saved = this.saved.get(this.heirs.get(r)!);
            // After a kill one program may trip over the token whose successor was lost. A second one that
            // does is racing the first to sign in.
            if (this.loose) { if (this.tripped.has(r)) this.raced++; this.tripped.add(r); }
            else if (saved === undefined || performance.now() - saved < AT_ONCE) this.raced++;
            else this.reused++;
            return send(400, { error: "invalid_grant" });
          }
          if (r !== this.refresh) return send(400, { error: "invalid_grant" });
          const next = this.grant();
          this.heirs.set(r, next.refresh_token);
          return send(200, next);
        }
        const sum = createHash("sha256").update(f.get("code_verifier") ?? "").digest("base64url");
        if (sum !== this.challenge) return send(400, { error: "invalid_grant" });
        this.loose = false;
        this.signing = 0;
        const next = this.grant();
        this.signed = next.refresh_token;
        return send(200, next);
      }
      case "/mcp": {
        if (!this.access || auth !== `Bearer ${this.access}`) return send(401, {}, { "WWW-Authenticate": "Bearer" });
        const m = JSON.parse(body);
        return send(200, { jsonrpc: "2.0", id: m.id, result: { resultType: "complete", content: [{ type: "text", text: `${this.name}:${m.params.name}` }] } });
      }
    }
    send(404, {});
  }
}

interface Program { p: ChildProcess; ready: boolean; killed: boolean; pending: Set<string> }
interface App { dir: string; vault: string; fakes: Fake[]; programs: (Program | undefined)[]; ended: Record<string, string>; lost: Set<string>; tried: Set<string>; problems: string[]; warnings: string[]; starting: number; watch: ReturnType<typeof setInterval> }

/// What the file holds, or why it is not fit to read. A file that is not there yet holds nothing.
function shelf(app: App): Record<string, string> {
  let text: string;
  try {
    if (statSync(app.vault).mode & 0o077) app.problems.push("others can read the vault");
    text = readFileSync(app.vault, "utf8");
  } catch { return {}; }
  try {
    const all = JSON.parse(text);
    for (const [key, value] of Object.entries(all)) {
      if (typeof value !== "string") throw new Error("a secret is not text");
      for (const f of app.fakes) {
        if (key === `mcp grant ${f.base}/mcp`) { const r = JSON.parse(value).refresh; if (r && !f.saved.has(r)) f.saved.set(r, performance.now()); }
        const other = app.fakes.find((x) => x !== f)!;
        if (key.includes(f.base) && (value.includes(`"${other.name}-`) || value.includes(other.base))) app.problems.push(`the vault keeps ${other.name}'s secrets for ${f.name}`);
      }
    }
    return all;
  } catch (e) {
    app.problems.push(`the vault cannot be read: ${e} in ${JSON.stringify(text.slice(0, 60))} of ${text.length}`);
    return {};
  }
}

/// The program in `slot`, started if it is not running. Two calls of one round get the same one.
function program(app: App, slot: number): Promise<Program> {
  const was = app.programs[slot];
  if (was && !was.killed) return until(() => was.ready, 30_000).then(() => was);
  return start(app, slot);
}

async function start(app: App, slot: number): Promise<Program> {
  const fake = app.fakes[slot % SERVERS.length];
  const p = spawn(CLIENT, [fake.base + "/mcp"], { env: { ...process.env, MCP_CONFORMANCE_SCENARIO: "auth/shared", SIGN_IN_VAULT: app.vault }, stdio: ["pipe", "pipe", "pipe"] });
  const me: Program = { p, ready: false, killed: false, pending: new Set() };
  app.programs[slot] = me;
  let rest = "", errors = "";
  p.stdout!.on("data", (d) => {
    const lines = (rest + d).split("\n");
    rest = lines.pop()!;
    for (const l of lines) {
      if (l === "ready") me.ready = true;
      const at = l.indexOf(" ");
      if (at > 0) { app.ended[l.slice(0, at)] = (app.ended[l.slice(0, at)] ? app.ended[l.slice(0, at)] + " AGAIN " : "") + l.slice(at + 1); me.pending.delete(l.slice(0, at)); }
    }
  });
  p.stderr!.on("data", (d) => {
    const lines = (errors + d).split("\n");
    errors = lines.pop()!;
    for (const l of lines) if (l) app.warnings.push(`${slot}: ${l}`);
  });
  p.stdin!.on("error", () => {});
  p.once("exit", (code, signal) => { if (!me.killed) app.problems.push(`program ${slot} ended by itself with ${code ?? signal}`); });
  if (!(await until(() => me.ready, 30_000))) throw new Error("a client did not start");
  return me;
}

const clients = host<App, Act, string, Snap>({
  async open() {
    const dir = mkdtempSync(join(tmpdir(), "mcp-vault-"));
    const app: App = { dir, vault: join(dir, "kept", "vault.json"), fakes: SERVERS.map((n) => new Fake(n)), programs: [], ended: {}, lost: new Set(), tried: new Set(), problems: [], warnings: [], starting: 0, watch: undefined as any };
    for (const f of app.fakes) await f.start();
    // Reads between the steps too, as another program might at any moment.
    app.watch = setInterval(() => shelf(app), 1);
    // The user signs in to each server once, before the programs crowd in.
    for (let slot = 0; slot < SERVERS.length; slot++) {
      const me = await program(app, slot);
      me.p.stdin!.write(`first${slot}\n`);
      if (!(await until(() => app.ended[`first${slot}`] !== undefined, 30_000))) throw new Error("the first call did not end");
    }
    return app;
  },
  async act(app, a) {
    if (a.op === "call") {
      // Starting a program takes a while, and a `settle` of the same round must not miss this call.
      app.starting++;
      const me = await program(app, a.slot).finally(() => app.starting--);
      me.pending.add(a.id);
      me.p.stdin!.write(a.id + "\n");
      await pause(3);
    } else if (a.op === "expire") {
      // A call signs in twice at most before it gives up, and signing in takes as long as several steps
      // here. So a token does not run out again under a call that has seen one run out.
      const waiting = app.programs.flatMap((x, slot) => (x && !x.killed && slot % SERVERS.length === a.server ? [...x.pending] : []));
      if (waiting.some((id) => app.tried.has(id))) return "";
      for (const id of waiting) app.tried.add(id);
      app.fakes[a.server].access = "";
    }
    else if (a.op === "kill") {
      const me = app.programs[a.slot];
      if (!me || me.killed || !me.ready) return "";
      await pause(a.after);
      const fake = app.fakes[a.slot % SERVERS.length];
      me.killed = true;
      // Only a program with something to do can lose anything.
      if (me.pending.size) { fake.loose = true; fake.wants = true; fake.tripped.clear(); }
      for (const id of me.pending) app.lost.add(id);
      const busy = me.pending.size > 0;
      me.p.kill("SIGKILL");
      await ended(me.p);
      // The server may still be reading what the program sent last.
      if (busy) { await pause(10); fake.tripped.clear(); fake.loose = true; fake.wants = true; }
    } else {
      await until(() => app.starting === 0 && app.programs.every((x) => !x || x.killed || x.pending.size === 0), 30_000);
      await pause(20);
    }
    return "";
  },
  observe(app) {
    const all = shelf(app);
    const pending = app.programs.flatMap((x) => (x && !x.killed ? [...x.pending] : []));
    return {
      ended: { ...app.ended }, pending, problems: [...app.problems, ...app.fakes.flatMap((f) => f.foreign)], warnings: [...app.warnings],
      servers: app.fakes.map((f) => {
        let kept = "";
        try { kept = JSON.parse(all[`mcp grant ${f.base}/mcp`] ?? "{}").refresh ?? ""; } catch {}
        return { name: f.name, visits: f.visits, needed: f.needed, reused: f.reused, raced: f.raced, trace: f.trace.slice(-40), loose: f.loose, refresh: f.refresh, kept };
      }),
    };
  },
  async close(app) {
    clearInterval(app.watch);
    const live = app.programs.filter((x): x is Program => !!x && !x.killed);
    for (const x of live) { x.killed = true; x.p.stdin!.end(); }
    const codes = await Promise.all(live.map((x) => Promise.race([ended(x.p), pause(30_000).then(() => "nothing: it hangs")])));
    for (const x of app.programs) x?.p.kill("SIGKILL");
    for (const f of app.fakes) { f.server.closeAllConnections(); f.server.close(); }
    rmSync(app.dir, { recursive: true, force: true });
    const bad = codes.filter((c) => c !== 0);
    if (bad.length) throw new Error(`a client ended with ${bad}`);
  },
});

interface State { n: number; settled: boolean }

export default test<Act, State, { clients: typeof clients }>({
  id: "vault", maxSteps: 14, concurrency: 3, hosts: { clients },
  state: () => ({ n: 0, settled: false }),
  choices(): Choice<Act>[] {
    const slots = Array.from({ length: PROGRAMS }, (_, i) => i);
    return [
      ...slots.map((slot) => choice<Act>({ op: "call", id: "t", slot }, 4)),
      ...SERVERS.map((_, server) => choice<Act>({ op: "expire", server }, 3)),
      ...slots.flatMap((slot) => [0, 4, 9].map((after) => choice<Act>({ op: "kill", slot, after }))),
      choice<Act>({ op: "settle" }, 4),
    ];
  },
  act(w, a) {
    w.state.settled = a.op === "settle";
    w.hosts.clients.send(a.op === "call" ? { ...a, id: `t${w.state.n++}` } : a);
  },
  check(w) {
    const s = w.snapshots.clients;
    assert(s.problems.length === 0, "vault-readable-and-unmixed", s.problems.join("; "));
    assert(s.warnings.length === 0, "no-warnings", s.warnings.join("; "));
    for (const f of s.servers) {
      assert(f.reused + f.raced === 0, "refresh-once", `${f.reused + f.raced} times a refresh token of ${f.name} was shown again, or two programs signed in at once: ${f.trace.join(", ")}`);
      assert(f.visits <= f.needed, "login-not-lost", `the user signed in to ${f.name} ${f.visits} times, and ${f.needed} were needed`);
      if (w.state.settled && !f.loose) assert(f.kept === f.refresh, "vault-holds-the-login", `${f.name} gave out ${f.refresh} last, and the vault holds ${f.kept || "nothing"}`);
    }
    if (w.state.settled) assert(s.pending.length === 0, "all-calls-end", `${s.pending} have not ended`);
    for (const [id, how] of Object.entries(s.ended)) {
      const name = /^(A|B):/.exec(how.slice(3))?.[1];
      assert(how === `ok ${name}:${id}`, "own-answer", `${id}: ${how}\n${s.servers.map((f) => `${f.name}: ${f.trace.join(", ")}`).join("\n")}`);
      w.collect("answered");
    }
    if (s.servers.some((f) => f.loose)) w.collect("killed-while-busy");
  },
});
