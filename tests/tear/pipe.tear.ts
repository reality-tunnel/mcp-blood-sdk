// The real client and a server program that this test controls: it answers late, out of order, in
// pieces, twice or with ids nobody asked for, says nothing, writes rubbish, exits and is restarted,
// while calls overlap, are cancelled or run out of time. Every call ends once, with its own answer
// or a failure that fits what happened, the server hears of each call it need not finish, lines
// never mix, and no program is left behind.
//
// The client's threads and clock are its own, so the checks that name a time ("soon") can fail on a
// machine that is busy. The others cannot.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { spawn, type ChildProcess } from "node:child_process";
import { rmSync } from "node:fs";
import { createServer, type Server, type Socket } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { ended, pause, until } from "./server";

const CLIENT = process.env.MCP_CLIENT ?? fileURLToPath(new URL("../../build/conformance-client", import.meta.url));
const FAKE = fileURLToPath(new URL("./fake-program.ts", import.meta.url));
/// How long the client lets the server say nothing.
const QUIET = 400;
/// What a thread and a pipe may take on a busy machine.
const SOON = Number(process.env.SOON_MS ?? 200);
const BIG = 150_001;

type How = "whole" | "pieces" | "twice" | "strays";
type Act =
  | { op: "call"; tag: string } | { op: "big"; tag: string } | { op: "wide"; tag: string }
  | { op: "answer"; tag: string; how: How } | { op: "progress"; tag: string }
  | { op: "listen"; tag: string } | { op: "agree"; tag: string } | { op: "change"; tag: string } | { op: "finish"; tag: string; how: "result" | "cancelled" }
  | { op: "cancel"; tag: string } | { op: "restart"; tag: string }
  | { op: "exit" } | { op: "rubbish" } | { op: "stubborn" } | { op: "wait" } | { op: "settle" };

interface Life { socket: Socket; pid: number; gone: boolean; requests: Map<string, number> }
interface Call {
  tag: string; line: number; big: boolean; began: number; heard: number; before?: number; ended?: number; how?: string; again?: boolean;
  answered?: number; cancelled?: number;
  /// For a subscription: when the server agreed to it, the changes it then sent for sure and perhaps, and what the client made of them.
  feed: boolean; early?: boolean; agreed?: number; sure: number; perhaps: number; changes: string[];
  /// The server was gone, or went, while the call ran.
  lost: boolean; rubbish: boolean; restarted: boolean;
  /// Something this test saw: the call should have ended by then, and had not.
  slow?: string;
}
interface App { client: ChildProcess; listener: Server; path: string; lives: Life[]; calls: Call[]; lines: number; listens: string[]; restarts: Record<string, string>; told: Record<string, number>; dead: boolean; spoilt: boolean; problems: string[] }
interface Snap { calls: Call[]; problems: string[]; alive: boolean; cancels: Record<string, number>; uncancelled: string[] }

let made = 0;
const life = (app: App) => app.lives[app.lives.length - 1];
const open = (app: App) => app.calls.filter((c) => c.ended === undefined);

function listen(app: App, socket: Socket) {
  const me: Life = { socket, pid: 0, gone: false, requests: new Map() };
  let rest = "";
  socket.setEncoding("utf8");
  socket.on("data", (d: any) => {
    const lines = (rest + d).split("\n");
    rest = lines.pop()!;
    for (const l of lines) {
      const m = JSON.parse(l);
      if (m.pid) { me.pid = m.pid; app.lives.push(me); app.dead = app.spoilt = false; continue; }
      let got: any;
      try { got = JSON.parse(m.line); } catch { app.problems.push(`the server read a line that is not JSON: ${m.line.slice(0, 80)}`); continue; }
      if (got.method === "notifications/cancelled") {
        const name = [...me.requests].find(([, id]) => id === got.params.requestId)?.[0];
        if (name === undefined) app.problems.push(`the server was told to cancel ${got.params.requestId}, which it never got`);
        else app.told[name] = (app.told[name] ?? 0) + 1;
      }
      else if (got.method === "subscriptions/listen" && typeof got.id === "number" && app.listens.length) me.requests.set(app.listens.shift()!, got.id);
      else if (got.method === "tools/call" && typeof got.id === "number") {
        if (app.lives.some((x) => [...x.requests.values()].includes(got.id))) app.problems.push(`the id ${got.id} was used twice`);
        if (got.params.arguments.text !== undefined && got.params.arguments.text !== "é".repeat(BIG) && got.params.arguments.text !== "x".repeat(BIG)) app.problems.push(`${got.params.name} arrived damaged`);
        me.requests.set(got.params.name, got.id);
      } else app.problems.push(`the server read something unexpected: ${m.line.slice(0, 80)}`);
    }
  });
  socket.on("close", () => { me.gone = true; });
  socket.on("error", () => {});
}

const say = (app: App, text: string) => { if (!life(app).gone) life(app).socket.write(JSON.stringify({ write: text }) + "\n"); };
const result = (id: unknown, text: string) => JSON.stringify({ jsonrpc: "2.0", id, result: { resultType: "complete", content: [{ type: "text", text }] } }) + "\n";

/// Waits for calls that have every reason to end, and notes those that do not.
async function expectEnd(app: App, calls: Call[], ms: number, why: string) {
  await until(() => calls.every((c) => c.ended !== undefined), ms);
  for (const c of calls) if (c.ended === undefined) c.slow = `${c.tag} had not ended ${ms} ms after ${why}`;
}

const client = host<App, Act, string, Snap>({
  async open() {
    const path = join(tmpdir(), `mcp-pipe-${process.pid}-${made++}.sock`);
    const app: App = { client: undefined as any, listener: createServer(), path, lives: [], calls: [], lines: 0, listens: [], restarts: {}, told: {}, dead: false, spoilt: false, problems: [] };
    app.listener.on("connection", (s) => listen(app, s));
    await new Promise<void>((r) => app.listener.listen(path, r));
    const p = spawn(CLIENT, ["--", process.execPath, FAKE, path], {
      env: { ...process.env, MCP_CONFORMANCE_SCENARIO: "local/drive", QUIET_MS: String(QUIET), TOTAL_MS: "4000" }, stdio: ["pipe", "pipe", process.env.MCP_SHOW ? "inherit" : "ignore"],
    });
    app.client = p;
    let rest = "", ready = false;
    p.stdout!.setEncoding("utf8");
    p.stdout!.on("data", (d: any) => {
      const lines = (rest + d).split("\n");
      rest = lines.pop()!;
      for (const l of lines) {
        if (l === "ready") ready = true;
        const [tag, how, ...more] = l.split(" ");
        if (how === "change") app.calls.find((x) => x.tag === tag)?.changes.push(more.join(" "));
        if (how !== "ok" && how !== "failed") continue;
        const text = `${how} ${more.join(" ")}`.trim();
        if (tag.startsWith("r")) { app.restarts[tag] = text; continue; }
        const c = app.calls.find((x) => x.tag === tag);
        if (!c) app.problems.push(`an answer for ${tag}, which nobody called`);
        else if (c.ended !== undefined) c.again = true;
        else { c.ended = performance.now(); c.how = text; }
      }
    });
    if (!(await until(() => ready && app.lives.length === 1, 5000))) throw new Error("the client did not start");
    return app;
  },
  async act(app, a) {
    const now = performance.now();
    const tell = (line: string) => { app.lines++; app.client.stdin!.write(line + "\n"); };
    const sent = (c: Call) => !life(app).gone && life(app).requests.has(c.tag);
    if (a.op === "call" || a.op === "big" || a.op === "wide" || a.op === "listen") {
      const c: Call = { tag: a.tag, line: app.lines, big: a.op === "big" || a.op === "wide", feed: a.op === "listen", sure: 0, perhaps: 0, changes: [], began: now, heard: now, lost: app.dead, rubbish: app.spoilt, restarted: false };
      app.calls.push(c);
      if (a.op === "listen") app.listens.push(a.tag);
      tell(a.op === "call" || a.op === "listen" ? `${a.op} ${a.tag}` : `${a.op} ${a.tag} ${BIG}`);
      // Until the server has it, or the client has given it up.
      await until(() => sent(c) || c.ended !== undefined, 300);
      app.listens = app.listens.filter((t) => t !== a.tag);
    } else if (a.op === "agree" || a.op === "change" || a.op === "finish") {
      const c = app.calls.find((x) => x.tag === a.tag)!;
      const id = life(app).requests.get(a.tag);
      if (id === undefined || life(app).gone) return "";
      const about = (method: string, sub: unknown, params: object = {}) => JSON.stringify({ jsonrpc: "2.0", method, params: { ...params, _meta: { "io.modelcontextprotocol/subscriptionId": sub } } }) + "\n";
      const steady = c.ended === undefined && c.cancelled === undefined && !c.lost && !c.rubbish;
      if (a.op === "agree") {
        // Too late is for the clock to decide, so the server is in time or says nothing.
        if (c.agreed !== undefined || c.early || now - c.began > QUIET - SOON) return "";
        say(app, about("notifications/tools/list_changed", 99_999) + about("notifications/subscriptions/acknowledged", id, { notifications: { toolsListChanged: true, promptsListChanged: true } }));
        if (c.ended === undefined) c.agreed = now;
      } else if (a.op === "change") {
        // Before the server agreed, a change says nothing, and it must not keep the client waiting either.
        if (c.agreed === undefined) {
          if (!steady) return "";
          c.early = true;
          say(app, about("notifications/tools/list_changed", id));
          await pause(15);
          return "";
        }
        say(app, about("notifications/tools/list_changed", id) + about("notifications/prompts/list_changed", id));
        if (steady) c.sure++; else if (c.ended === undefined) c.perhaps++;
      } else {
        say(app, a.how === "result" ? JSON.stringify({ jsonrpc: "2.0", id, result: {} }) + "\n" : JSON.stringify({ jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id } }) + "\n");
        if (c.ended === undefined && c.answered === undefined) c.answered = now;
        if (steady && (c.agreed !== undefined || now - c.began < QUIET - SOON)) { await expectEnd(app, [c], SOON, "the server ended it"); return ""; }
      }
      await pause(15);
    } else if (a.op === "answer" || a.op === "progress") {
      const c = app.calls.find((x) => x.tag === a.tag)!;
      const id = life(app).requests.get(a.tag);
      if (id === undefined || life(app).gone) return "";
      if (a.op === "progress") {
        say(app, JSON.stringify({ jsonrpc: "2.0", method: "notifications/progress", params: { progressToken: id, progress: 1 } }) + "\n");
        if (c.ended === undefined) { c.before = c.heard; c.heard = now; }
        await pause(10);
        return "";
      }
      const line = result(id, a.tag);
      // It is the client's turn to be quick only if nothing else has ended the call, or is about to.
      const due = c.ended === undefined && c.cancelled === undefined && !c.lost && !c.rubbish && now - c.heard < QUIET - SOON;
      if (a.how === "strays") {
        say(app, result(99_999, "nobody's") + result(String(id), "a string's") + result(null, "null's") + JSON.stringify({ jsonrpc: "2.0", id, method: "ping" }) + "\n" +
          JSON.stringify({ jsonrpc: "2.0", method: "notifications/progress", params: { progressToken: 99_999, progress: 1 } }) + "\n\r\n" +
          JSON.stringify({ jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: id } }) + "\n");
      }
      if (a.how === "pieces") {
        for (const at of [1, Math.floor(line.length / 2), line.length - 1]) {
          say(app, line.slice(at === 1 ? 0 : at === line.length - 1 ? Math.floor(line.length / 2) : 1, at));
          await pause(4);
        }
        say(app, "\n");
      } else say(app, line);
      if (a.how === "twice") say(app, result(id, "again") + result(id, "and again"));
      if (c.ended === undefined && c.answered === undefined) c.answered = performance.now();
      if (due) await expectEnd(app, [c], SOON, "its answer"); else await pause(10);
    } else if (a.op === "cancel") {
      const c = app.calls.find((x) => x.tag === a.tag)!;
      if (c.ended === undefined && c.cancelled === undefined) c.cancelled = now;
      tell(`cancel ${c.line}`);
      // A cancelled thread that sleeps notices within 250 ms.
      await expectEnd(app, [c], 250 + SOON, "it was cancelled");
    } else if (a.op === "restart") {
      const waiting = open(app);
      const broken = app.dead || app.spoilt;
      tell(`restart ${a.tag}`);
      await until(() => app.restarts[a.tag] !== undefined, 3000);
      if (broken) { for (const c of waiting) c.restarted = true; await until(() => !life(app).gone, 1000); }
      await pause(10);
    } else if (a.op === "exit" || a.op === "rubbish") {
      if (life(app).gone || app.spoilt) return "";
      const waiting = open(app);
      for (const c of waiting) if (a.op === "exit") c.lost = true; else c.rubbish = true;
      if (a.op === "exit") { app.dead = true; life(app).socket.write(JSON.stringify({ exit: 3 }) + "\n"); }
      else { app.spoilt = true; say(app, "Listening on port 1\n"); }
      await expectEnd(app, waiting, 700 + SOON, a.op === "exit" ? "the server ended" : "the server wrote rubbish");
    } else if (a.op === "stubborn") {
      if (!life(app).gone) life(app).socket.write(JSON.stringify({ stubborn: true }) + "\n");
    } else if (a.op === "wait") await pause(QUIET / 2 + 20);
    else {
      await expectEnd(app, open(app).filter((c) => c.agreed === undefined), QUIET + 2 * SOON, "the server went quiet");
      await pause(40);
    }
    return "";
  },
  observe(app) {
    const uncancelled: string[] = [];
    const told = app.told;
    // Calls that the server still works on although the client gave them up.
    for (const c of app.calls) {
      if (c.ended === undefined || c.answered !== undefined || c.lost || c.rubbish || c.restarted) continue;
      if (life(app).requests.has(c.tag) && !life(app).gone && !told[c.tag] && performance.now() - c.ended > SOON) uncancelled.push(c.tag);
    }
    return { calls: app.calls.map((c) => ({ ...c })), problems: [...app.problems], alive: app.client.exitCode === null && app.client.signalCode === null, cancels: { ...told }, uncancelled };
  },
  async close(app) {
    app.client.stdin!.end();
    // Calls time out, and a stubborn server gets two graces of 500 ms.
    const code = await Promise.race([ended(app.client), pause(6000).then(() => "nothing: it hangs")]);
    app.client.kill("SIGKILL");
    await pause(30);
    const left = app.lives.filter((l) => { try { process.kill(l.pid, 0); return true; } catch { return false; } });
    for (const l of left) { try { process.kill(l.pid, "SIGKILL"); } catch {} }
    for (const l of app.lives) l.socket.destroy();
    await new Promise((r) => app.listener.close(r));
    rmSync(app.path, { force: true });
    if (code !== 0) throw new Error(`the client ended with ${code}`);
    if (left.length) throw new Error(`${left.length} server programs were left running`);
  },
});

interface State { n: number; tags: string[]; settled: boolean }

export default test<Act, State, { client: typeof client }>({
  id: "pipe", maxSteps: 24, hosts: { client },
  state: () => ({ n: 0, tags: [], settled: false }),
  choices(w): Choice<Act>[] {
    const tag = `c${w.state.n}`;
    const recent = w.state.tags.filter((t) => t.startsWith("c")).slice(-4);
    const feeds = w.state.tags.filter((t) => t.startsWith("l")).slice(-2);
    return [
      choice<Act>({ op: "call", tag }, 24), choice<Act>({ op: "big", tag }), choice<Act>({ op: "wide", tag }), choice<Act>({ op: "listen", tag: `l${w.state.n}` }, 6),
      ...feeds.flatMap((t) => [
        choice<Act>({ op: "agree", tag: t }, 14), choice<Act>({ op: "change", tag: t }, 4), choice<Act>({ op: "cancel", tag: t }),
        choice<Act>({ op: "finish", tag: t, how: "result" }), choice<Act>({ op: "finish", tag: t, how: "cancelled" }),
      ]),
      ...recent.flatMap((t) => [
        ...(["whole", "pieces", "twice", "strays"] as How[]).map((how) => choice<Act>({ op: "answer", tag: t, how }, 2)),
        choice<Act>({ op: "progress", tag: t }), choice<Act>({ op: "cancel", tag: t }),
      ]),
      choice<Act>({ op: "exit" }, 2), choice<Act>({ op: "rubbish" }), choice<Act>({ op: "restart", tag: `r${w.state.n}` }, 3),
      choice<Act>({ op: "stubborn" }), choice<Act>({ op: "wait" }, 3), choice<Act>({ op: "settle" }, 3),
    ];
  },
  act(w, a) {
    w.state.settled = a.op === "settle";
    if (a.op === "call" || a.op === "big" || a.op === "wide" || a.op === "listen") w.state.tags.push(a.tag);
    w.state.n += 1;
    w.hosts.client.send(a);
  },
  check(w) {
    const s = w.snapshots.client;
    assert(s.alive, "client-alive", "the client is gone");
    assert(s.problems.length === 0, "lines-are-whole", s.problems.join("; "));
    assert(s.uncancelled.length === 0, "server-hears-of-given-up-calls", `no cancellation for ${s.uncancelled}`);
    for (const c of s.calls) {
      assert(!c.again, "ends-once", `${c.tag} ended twice`);
      assert((s.cancels[c.tag] ?? 0) <= 1, "cancelled-once", `${c.tag} was cancelled ${s.cancels[c.tag]} times`);
      assert(c.slow === undefined, "ends-soon", c.slow ?? "");
      if (c.feed) {
        const tools = c.changes.filter((x) => x === "tools").length;
        assert(c.changes.every((x, i) => (i === 0 ? x === "agreed" : x === "tools")) && (c.changes.length === 0 || c.agreed !== undefined), "changes-follow-agreement", `${c.tag} saw ${c.changes}`);
        assert(tools <= c.sure + c.perhaps, "changes-once", `${c.tag} saw ${tools} changes of ${c.sure + c.perhaps}`);
        if (w.state.settled) assert(tools >= c.sure && (c.agreed === undefined || c.changes.length > 0), "all-changes-arrive", `${c.tag} saw ${c.changes} for ${c.sure} changes`);
      }
      if (c.how === undefined) { assert(!w.state.settled || c.agreed !== undefined, "all-calls-end", `${c.tag} has not ended`); continue; }
      if (c.feed && c.changes.includes("tools")) w.collect("changes-seen");
      const took = c.ended! - c.heard;
      if (c.feed && c.how.startsWith("ok ")) { assert(c.how === "ok by server" && c.answered !== undefined && c.agreed !== undefined, "own-answer", `${c.tag}: ${c.how}`); w.collect("subscription-ended"); }
      else if (c.how.includes("never acknowledged")) {
        // The server ended it, or the time for agreeing had passed when a change came. Without a change the client "said nothing".
        const late = c.early && c.ended! - c.began > QUIET - 60;
        assert(c.feed && (c.answered !== undefined || late) && c.agreed === undefined, "fitting-failure", `${c.tag} after ${Math.round(c.ended! - c.began)} ms: ${c.how}`);
        w.collect("never-agreed");
      }
      else if (c.how.includes("said nothing") && c.agreed !== undefined) assert(false, "fitting-failure", `${c.tag} was agreed to, and then: ${c.how}`);
      else if (c.how.startsWith("ok ")) {
        assert(c.how === `ok ${c.tag}` && c.answered !== undefined, "own-answer", `${c.tag}: ${c.how}`);
        assert(!s.cancels[c.tag], "answered-is-not-cancelled", `${c.tag} was answered and then cancelled`);
        w.collect("answered");
      } else if (c.how.includes("was cancelled")) { assert(c.cancelled !== undefined, "fitting-failure", `${c.tag}: ${c.how}`); w.collect("cancelled"); }
      // The last message may still have been on its way when the client gave up.
      else if (c.how.includes("said nothing")) { assert(took > QUIET - 60 || (took < SOON && c.before !== undefined && c.ended! - c.before > QUIET - 60), "fitting-failure", `${c.tag} after ${Math.round(took)} ms: ${c.how}`); w.collect("timed-out"); }
      else if (c.how.includes("exit code 3") || c.how.includes("closed its")) { assert(c.lost, "fitting-failure", `${c.tag}: ${c.how}`); w.collect("server-ended"); }
      else if (c.how.includes("other than JSON-RPC")) { assert(c.rubbish, "fitting-failure", `${c.tag}: ${c.how}`); w.collect("rubbish"); }
      else if (c.how.includes("was restarted")) { assert(c.restarted, "fitting-failure", `${c.tag}: ${c.how}`); w.collect("restarted"); }
      else assert(false, "fitting-failure", `${c.tag}: ${c.how}`);
    }
  },
});
