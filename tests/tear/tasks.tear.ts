// Tasks that are created, asked about, answered, cancelled and listened to, all at once. A task
// reaches one final state and keeps it, its result is its own, an acknowledged answer or
// cancellation shows in every later look, and listeners end up knowing what `tasks/get` knows.
//
// With MCP_TASK_TTL_MS set, the server keeps tasks for that long, and the model also checks that they
// are forgotten on time.
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { open, post, type Stream } from "./rpc";
import { pause, startHttp } from "./server";

const KINDS = ["quick", "slow", "ask", "two", "crash"] as const;
type Kind = (typeof KINDS)[number];
type Act =
  | { op: "create"; task: number; kind: Kind }
  | { op: "get"; task: number }
  | { op: "answer"; task: number; key: string }
  | { op: "cancel"; task: number }
  | { op: "listen"; task: number }
  | { op: "rush" }
  | { op: "settle" };

/** One look at a task: when it was asked, when it was answered, and what was seen. */
interface Look { sent: number; got: number; status: string; text: string; keys: string[] }
interface Ack { op: "answer" | "cancel"; key: string; sent: number; got: number; ok: boolean; why: string }
interface Task { kind: Kind; made: number; id: string; looks: Look[]; acks: Ack[]; heard: string[][]; refused: string }
interface App { server: Awaited<ReturnType<typeof startHttp>>; tasks: (Task | undefined)[]; streams: Stream[][]; /** How much is under way, other than settling. */ acting: number }
interface Snap { tasks: (Task | undefined)[]; now: (Look | undefined)[]; alive: boolean }
interface State { made: Kind[]; quiet: boolean; round: number }

const TTL = Number(process.env.MCP_TASK_TTL_MS ?? 0);
const SETTLE = 1300;
const MISSING = "missing";
const FINAL = ["completed", "failed", "cancelled", MISSING];
const KEYS: Record<Kind, string[]> = { quick: [], slow: [], crash: [], ask: ["confirm"], two: ["first", "second"] };

const start = (kind: Kind, n: number) => ({
  quick: { name: "slow_compute", arguments: { seconds: 0, label: `t${n}` } },
  slow: { name: "slow_compute", arguments: { seconds: 1, label: `t${n}` } },
  ask: { name: "confirm_delete", arguments: { filename: `t${n}` } },
  two: { name: "multi_input", arguments: {} },
  crash: { name: "protocol_error_job", arguments: {} },
})[kind];

const wanted = (kind: Kind, n: number) => ({ quick: `Computed t${n}`, slow: `Computed t${n}`, ask: `Deleted t${n}`, two: "Both answered", crash: "" })[kind];

const look = (sent: number, answer: any): Look => {
  const got = performance.now();
  if (answer.error) return { sent, got, status: answer.error.message === "Task not found" ? MISSING : `error ${JSON.stringify(answer.error)}`, text: "", keys: [] };
  const t = answer.result;
  return { sent, got, status: t.status, text: t.result?.content?.[0]?.text ?? t.error?.message ?? "", keys: Object.keys(t.inputRequests ?? {}) };
};

const get = async (app: App, t: Task) => look(performance.now(), await post(app.server.port, "tasks/get", { taskId: t.id }, t.id));

const answer = async (app: App, t: Task, key: string) => {
  // An update before the first question succeeds but its unknown keys are ignored.
  // Observe the question first. Later updates may still race, repeat or follow a cancellation.
  const deadline = performance.now() + 30_000;
  while (t.looks.every((l) => l.status === "working")) {
    const state = await get(app, t);
    t.looks.push(state);
    if (state.status !== "working") break;
    if (performance.now() >= deadline) throw new Error(`task ${t.id} never asked for input`);
    await pause(10);
  }
  const sent = performance.now();
  const content = key === "confirm" ? { confirm: true } : { name: key };
  const r = await post(app.server.port, "tasks/update", { taskId: t.id, inputResponses: { [key]: { action: "accept", content } } }, t.id);
  t.acks.push({ op: "answer", key, sent, got: performance.now(), ok: !r.error, why: JSON.stringify(r.error ?? "") });
};

async function act(app: App, a: Exclude<Act, { op: "settle" }>): Promise<string> {
  const { port } = app.server;
  if (a.op === "create") {
    const call = start(a.kind, a.task);
    const sent = performance.now();
    const r = await post(port, "tools/call", call, call.name);
    const t: Task = { kind: a.kind, made: sent, id: r.result?.taskId ?? "", looks: [], acks: [], heard: [], refused: r.result?.taskId ? "" : JSON.stringify(r) };
    if (t.id) t.looks.push({ sent, got: performance.now(), status: r.result.status, text: "", keys: [] });
    app.tasks[a.task] = t;
    // Tasks that ask are listened to from the start, the way `Client.wait_task` may.
    if (t.id && KEYS[a.kind].length > 0) (app.streams[a.task] ??= []).push(open(port, "subscriptions/listen", { notifications: { taskIds: [t.id] } }));
    return "";
  }
  if (a.op === "rush") {
    // Everything that can be answered is, at the same moment, while others look on.
    await Promise.all(app.tasks.flatMap((t) => (t?.id ? [...KEYS[t.kind].map((key) => answer(app, t, key)), get(app, t).then((l) => t.looks.push(l))] : [])));
    return "";
  }
  const t = app.tasks[a.task];
  // Its creation may be under way in this same round.
  if (!t?.id) return "";
  if (a.op === "get") t.looks.push(await get(app, t));
  if (a.op === "listen") (app.streams[a.task] ??= []).push(open(port, "subscriptions/listen", { notifications: { taskIds: [t.id] } }));
  if (a.op === "answer") await answer(app, t, a.key);
  if (a.op === "cancel") {
    const sent = performance.now();
    const r = await post(port, "tasks/cancel", { taskId: t.id }, t.id);
    t.acks.push({ op: "cancel", key: "", sent, got: performance.now(), ok: !r.error, why: JSON.stringify(r.error ?? "") });
  }
  return "";
}

const server = host<App, Act, string, Snap>({
  async open() { return { server: await startHttp(), tasks: [], streams: [], acting: 0 }; },
  async act(app, a) {
    if (a.op !== "settle") {
      app.acting++;
      try { return await act(app, a); } finally { app.acting--; }
    }
    await pause(SETTLE);
    // On a busy machine that is not enough, also for what else this round does. Nothing works for ever here, and every listener hears how it ended.
    const busy = async (t: Task | undefined, i: number) => {
      if (!t?.id) return false;
      const { status } = await get(app, t);
      const heard = (s: { got: any[] }) => s.got.filter((m) => m.method === "notifications/tasks").at(-1)?.params.status;
      return status === "working" || (status !== MISSING && (app.streams[i] ?? []).some((s) => heard(s) !== status));
    };
    for (const end = performance.now() + 30_000; performance.now() < end; await pause(20)) {
      if (app.acting === 0 && !(await Promise.all(app.tasks.map(busy))).some(Boolean)) break;
    }
    return "";
  },
  async observe(app) {
    const now = await Promise.all(app.tasks.map((t) => (t?.id ? get(app, t) : undefined)));
    const tasks = app.tasks.map((t, i) => t && {
      ...t, looks: [...t.looks], acks: [...t.acks],
      heard: (app.streams[i] ?? []).map((s) => s.got.filter((m) => m.method === "notifications/tasks").map((m) => m.params.status as string)),
    });
    return { tasks, now, alive: app.server.alive };
  },
  async close(app) {
    for (const s of app.streams.flat()) s.close();
    const code = await app.server.stop();
    if (code !== 0) throw new Error(`the server ended with ${code}`);
  },
});

export default test<Act, State, { server: typeof server }>({
  id: "tasks", maxSteps: 12, concurrency: 3, hosts: { server },
  state: () => ({ made: [], quiet: false, round: -1 }),
  choices(w): Choice<Act>[] {
    const out: Choice<Act>[] = KINDS.map((kind) => choice<Act>({ op: "create", task: w.state.made.length, kind }, kind === "slow" ? 2 : KEYS[kind].length > 0 ? 4 : 1));
    w.state.made.forEach((kind, task) => {
      out.push(choice<Act>({ op: "get", task }, 2), choice<Act>({ op: "cancel", task }, kind === "slow" ? 5 : 1), choice<Act>({ op: "listen", task }, 2));
      for (const key of KEYS[kind]) out.push(choice<Act>({ op: "answer", task, key }, 3));
    });
    out.push(choice<Act>({ op: "settle" }, 2), choice<Act>({ op: "rush" }, 2));
    return out;
  },
  act(w, a) {
    // Whatever else its round does is over long before a settle is.
    w.state.quiet = a.op === "settle" || (w.step === w.state.round && w.state.quiet);
    w.state.round = w.step;
    // Numbered here, because the actions of one round are drawn from the same list.
    if (a.op === "create") { w.hosts.server.send({ ...a, task: w.state.made.length }); w.state.made.push(a.kind); }
    else w.hosts.server.send(a);
  },
  check(w) {
    const { tasks, now, alive } = w.snapshots.server;
    assert(alive, "server-alive", "the server is gone");
    tasks.forEach((t, i) => {
      if (!t) return;
      assert(t.id !== "", "task-created", `task ${i}: ${t.refused}`);
      const seen = now[i]!;
      const looks = [...t.looks, seen];
      const age = seen.sent - t.made;
      for (const a of looks) {
        const where = `task ${i} (${t.kind}) ${JSON.stringify(looks.map((l) => l.status))}`;
        assert(["working", "input_required", ...FINAL].includes(a.status), "known-status", `${where}: ${a.status}`);
        if (a.status === MISSING) assert(TTL > 0 && a.got - t.made >= TTL - 50, "kept-for-its-lifetime", `${where}: gone after ${Math.round(a.got - t.made)} ms`);
        if (a.status === "completed") assert(a.text === wanted(t.kind, i), "own-result", `${where}: ${JSON.stringify(a.text)}`);
        if (a.status === "failed") assert(t.kind === "crash" && a.text === "The job crashed", "own-error", `${where}: ${JSON.stringify(a.text)}`);
        if (a.status === "input_required") assert(a.keys.length > 0 && a.keys.every((k) => KEYS[t.kind].some((own) => k === own || k.startsWith(`${own}-`))), "asks-its-own-questions", `${where}: ${a.keys}`);
        for (const b of looks) {
          if (b.sent <= a.got || b.status === MISSING) continue;
          if (FINAL.includes(a.status)) assert(b.status === a.status && b.text === a.text, "final-state-kept", `${where}: ${a.status} then ${b.status}`);
        }
        for (const k of t.acks) {
          if (!k.ok || a.sent <= k.got || a.status === MISSING) continue;
          if (k.op === "cancel") assert(FINAL.includes(a.status), "cancel-is-final", `${where}: ${a.status} after an acknowledged cancel`);
          else assert(!a.keys.includes(k.key), "answer-is-kept", `${where}: still asks ${k.key}`);
        }
      }
      for (const k of t.acks) assert(k.ok || k.why.includes("Task not found") && TTL > 0, "known-task-accepted", `task ${i}: ${k.op} got ${k.why}`);
      for (const heard of t.heard) {
        const end = heard.findIndex((s) => FINAL.includes(s));
        // The same final state may be told again, whenever someone tries to change it.
        const kept = end < 0 || heard.slice(end).every((s) => s === heard[end]);
        assert(kept, "listener-final-is-last", `task ${i} heard ${heard}`);
      }
      if (TTL > 0 && age > TTL + 150) assert(seen.status === MISSING, "forgotten-on-time", `task ${i}: ${seen.status} after ${Math.round(age)} ms`);
      if (!w.state.quiet || seen.status === MISSING) return;
      // Not the bare status: "failed 3 trials" reads like a failed test
      w.collect(`task-${seen.status}`);
      const answered = KEYS[t.kind].every((key) => t.acks.some((k) => k.ok && k.key === key));
      const cancelled = t.acks.some((k) => k.op === "cancel");
      if (!cancelled && (answered || KEYS[t.kind].length === 0)) assert(seen.status === (t.kind === "crash" ? "failed" : "completed"), "finishes", `task ${i} (${t.kind}): ${seen.status}`);
      if (!cancelled && !answered) assert(seen.status === "input_required", "waits-for-answers", `task ${i} (${t.kind}): ${seen.status}`);
      // A listener that was there in time knows the outcome without asking.
      for (const heard of t.heard) assert(heard.at(-1) === seen.status, "listener-knows", `task ${i} is ${seen.status}, heard ${heard}`);
    });
  },
});
