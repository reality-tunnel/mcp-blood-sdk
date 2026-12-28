// The real client, with calls that overlap while its tokens run out, are revoked, or cannot be
// refreshed. Every call ends, with its own answer unless signing in was refused. The user is asked
// only when no refresh token would do, tokens are refreshed only when needed and no refresh token is used twice, and no token goes astray.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { spawn, type ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { fileURLToPath } from "node:url";
import { ended, pause, until } from "./server";

const CLIENT = process.env.MCP_CLIENT ?? fileURLToPath(new URL("../../build/conformance-client", import.meta.url));

type Act = { op: "call"; id: string } | { op: "expire" } | { op: "revoke" } | { op: "deny" } | { op: "allow" } | { op: "settle" };
interface Snap { ended: Record<string, string>; asked: number; visits: number; needed: number; reused: number; needless: number; astray: string[]; alive: boolean }

/** An MCP server and its authorization server. */
class Fake {
  server!: Server; base = ""; n = 0; denied = false;
  access = ""; refresh = ""; challenge = "";
  visits = 0; reused = 0; needless = 0; astray: string[] = [];
  /** How often the user had to be asked: at first, and after each revocation that was noticed. */
  needed = 0; private wants = true;
  private spent = new Set<string>();

  async start() {
    this.server = createServer((q, s) => void this.handle(q, s)).listen(0, "127.0.0.1");
    await new Promise((r) => this.server.once("listening", r));
    this.base = `http://127.0.0.1:${(this.server.address() as { port: number }).port}`;
  }

  revoke() { this.access = this.refresh = ""; this.wants = true; }

  private grant() { this.n++; this.access = `a${this.n}`; this.refresh = `r${this.n}`; return { access_token: this.access, token_type: "Bearer", refresh_token: this.refresh }; }

  private async handle(q: IncomingMessage, s: ServerResponse) {
    let body = "";
    for await (const d of q) body += d;
    // Long enough for others to arrive meanwhile.
    await pause(2);
    const send = (status: number, value: unknown, head: Record<string, string> = {}) => s.writeHead(status, { "Content-Type": "application/json", ...head }).end(JSON.stringify(value));
    const url = new URL(q.url!, this.base);
    const auth = q.headers.authorization ?? "";
    if (url.pathname !== "/mcp" && auth.startsWith("Bearer")) this.astray.push(url.pathname);
    switch (url.pathname) {
      case "/.well-known/oauth-protected-resource/mcp":
        return send(200, { resource: this.base + "/mcp", authorization_servers: [this.base], scopes_supported: ["use"] });
      case "/.well-known/oauth-authorization-server":
        return send(200, {
          issuer: this.base, authorization_endpoint: this.base + "/authorize", token_endpoint: this.base + "/token", registration_endpoint: this.base + "/register",
          code_challenge_methods_supported: ["S256"], authorization_response_iss_parameter_supported: true,
        });
      case "/register": return send(201, { client_id: "me" });
      case "/authorize": {
        this.visits++;
        if (this.wants) { this.needed++; this.wants = false; }
        this.challenge = url.searchParams.get("code_challenge")!;
        const to = new URL(url.searchParams.get("redirect_uri")!);
        to.searchParams.set("state", url.searchParams.get("state")!);
        to.searchParams.set("iss", this.base);
        if (this.denied) { to.searchParams.set("error", "access_denied"); this.wants = true; } else to.searchParams.set("code", "c");
        return s.writeHead(302, { Location: to.href }).end();
      }
      case "/token": {
        const f = new URLSearchParams(body);
        if (f.get("grant_type") === "refresh_token") {
          const r = f.get("refresh_token")!;
          if (this.spent.has(r)) this.reused++;
          this.spent.add(r);
          if (this.access) this.needless++;
          return r === this.refresh ? send(200, this.grant()) : send(400, { error: "invalid_grant" });
        }
        const sum = createHash("sha256").update(f.get("code_verifier") ?? "").digest("base64url");
        return sum === this.challenge ? send(200, this.grant()) : send(400, { error: "invalid_grant" });
      }
      case "/mcp": {
        if (!this.access || auth !== `Bearer ${this.access}`) return send(401, {}, { "WWW-Authenticate": "Bearer" });
        const m = JSON.parse(body);
        return send(200, { jsonrpc: "2.0", id: m.id, result: { resultType: "complete", content: [{ type: "text", text: m.params.name }] } });
      }
    }
    send(404, {});
  }
}

interface App { fake: Fake; client: ChildProcess; ended: Record<string, string>; asked: number }

const client = host<App, Act, string, Snap>({
  async open() {
    const fake = new Fake();
    await fake.start();
    const p = spawn(CLIENT, [fake.base + "/mcp"], { env: { ...process.env, MCP_CONFORMANCE_SCENARIO: "auth/drive" }, stdio: ["pipe", "pipe", "ignore"] });
    const app: App = { fake, client: p, ended: {}, asked: 0 };
    let rest = "", ready = false;
    p.stdout!.on("data", (d) => {
      const lines = (rest + d).split("\n");
      rest = lines.pop()!;
      for (const l of lines) {
        if (l === "ready") ready = true;
        const at = l.indexOf(" ");
        if (at > 0) app.ended[l.slice(0, at)] = (app.ended[l.slice(0, at)] ? app.ended[l.slice(0, at)] + " AGAIN " : "") + l.slice(at + 1);
      }
    });
    if (!(await until(() => ready, 30_000))) throw new Error("the client did not start");
    return app;
  },
  async act(app, a) {
    if (a.op === "call") { app.asked++; app.client.stdin!.write(a.id + "\n"); }
    if (a.op === "expire") app.fake.access = "";
    if (a.op === "revoke") app.fake.revoke();
    if (a.op === "deny") app.fake.denied = true;
    if (a.op === "allow") app.fake.denied = false;
    if (a.op === "settle") await until(() => Object.keys(app.ended).length >= app.asked, 30_000);
    return "";
  },
  observe: ({ fake, ended, asked, client }) => ({
    ended: { ...ended }, asked, visits: fake.visits, needed: fake.needed, reused: fake.reused, needless: fake.needless, astray: [...fake.astray], alive: client.exitCode === null && client.signalCode === null,
  }),
  async close(app) {
    app.client.stdin!.end();
    const code = await Promise.race([ended(app.client), pause(30_000).then(() => "nothing: it hangs")]);
    app.client.kill("SIGKILL");
    app.fake.server.closeAllConnections();
    app.fake.server.close();
    if (code !== 0) throw new Error(`the client ended with ${code}`);
  },
});

export default test<Act, { n: number; settled: boolean; denied: boolean }, { client: typeof client }>({
  id: "sign-in", maxSteps: 14, concurrency: 3, hosts: { client },
  state: () => ({ n: 0, settled: false, denied: false }),
  choices: (w) => [
    choice<Act>({ op: "call", id: "t" }, 8), choice<Act>({ op: "expire" }, 3), choice<Act>({ op: "revoke" }), choice<Act>({ op: "settle" }, 3),
    w.state.denied ? choice<Act>({ op: "allow" }, 3) : choice<Act>({ op: "deny" }),
  ],
  act(w, a) {
    w.state.settled = a.op === "settle";
    if (a.op === "deny") w.state.denied = true;
    if (a.op === "allow") w.state.denied = false;
    w.hosts.client.send(a.op === "call" ? { op: "call", id: `t${w.state.n++}` } : a);
  },
  check(w) {
    const s = w.snapshots.client;
    assert(s.alive, "client-alive", "the client is gone");
    assert(s.reused === 0, "refresh-once", `${s.reused} refresh tokens were used again`);
    assert(s.needless === 0, "refreshed-only-when-needed", `${s.needless} refreshes replaced a token that was still good`);
    assert(s.astray.length === 0, "tokens-stay", `tokens went to ${s.astray}`);
    assert(s.visits <= s.needed, "asked-only-when-needed", `${s.visits} visits, ${s.needed} needed`);
    if (w.state.settled) assert(Object.keys(s.ended).length === s.asked, "all-calls-end", `${s.asked} asked, ${Object.keys(s.ended).length} ended`);
    for (const [id, how] of Object.entries(s.ended)) {
      if (how === `ok ${id}`) w.collect("answered");
      else {
        assert(how.startsWith("failed could not sign in: "), "own-answer", `${id}: ${how}`);
        w.collect("refused");
      }
    }
  },
});
