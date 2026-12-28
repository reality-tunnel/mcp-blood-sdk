// Calls that wait for signals and timers, given up and signaled in any order. Each name has at most
// one waiting call, a signal reaches it exactly once, and one that comes early is kept.
import { once } from "node:events";
import { createServer } from "node:http";
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { call, pause, said, until, type Server } from "./server";

type Act =
  | { op: "wait"; id: string; name: string; ms: number }
  | { op: "signal"; id: string; name: string; value: string }
  | { op: "cancel"; id: string }
  | { op: "settle"; ids: string[] };

interface Waiter { id: string; name: string; ms: number; value?: string; refused?: boolean; cancelled?: boolean; collected?: boolean }
interface State { n: number; settled: boolean; waiters: Waiter[]; early: Record<string, string> }
interface Snap { answers: Record<string, string[]>; alive: boolean }

const NAMES = ["a", "b"];
const TIMER = 60;
/// Only against what never happens.
const PATIENCE = 30_000;

export const waits = (id: string, start: () => Promise<Server>) => {
  const open = async () => {
    const admitted = new Set<string>();
    const probe = createServer((q, r) => {
      admitted.add(q.url!);
      r.end("ready");
    }).listen(0, "127.0.0.1");
    await once(probe, "listening");
    const { port } = probe.address() as { port: number };
    try {
      return { s: await start(), probe, admitted, port, turn: Promise.resolve() };
    } catch (error) {
      probe.close();
      throw error;
    }
  };

  async function act({ s, admitted, port }: Awaited<ReturnType<typeof open>>, a: Act) {
    if (a.op === "wait") {
      // Workers may take two calls in either order, even over stdio. The
      // wait driver issues this fetch after registering the call's signal.
      const urls = [`http://127.0.0.1:${port}/${a.id}`];
      s.ask(call(a.id, "wait_for", { signal: a.name, urls, ...(a.ms ? { ms: a.ms } : {}) }));
      assert(await until(() => admitted.has("/" + a.id), PATIENCE), "admitted", a.id);
    } else if (a.op === "signal") {
      s.ask(call(a.id, "send_signal", { signal: a.name, value: a.value }));
      await until(() => s.answers.has(a.id), PATIENCE);
      await pause(6);
      return said(s.answers.get(a.id)?.[0] ?? {});
    } else if (a.op === "cancel") {
      s.cancel(a.id);
      await pause(20);
    } else {
      // Those that have all they waited for. A little more time shows an answer that nobody should get.
      await until(() => a.ids.every((id) => s.answers.has(id)), PATIENCE);
      await pause(10);
    }
    return "";
  }

  const server = host<Awaited<ReturnType<typeof open>>, Act, string, Snap>({
    open,
    act(app, a) {
      // Sequence admissions, while the calls themselves still overlap.
      const turn = app.turn.then(() => act(app, a));
      app.turn = turn.then(() => {}, () => {});
      return turn;
    },
    observe: ({ s }) => ({ answers: Object.fromEntries([...s.answers].map(([k, v]) => [k, v.map(said)])), alive: s.alive }),
    async close({ s, probe }) {
      probe.close();
      const code = await s.stop();
      if (code !== 0) throw new Error(`the server ended with ${code}`);
    },
  });

  return test<Act, State, { server: typeof server }>({
    id, maxSteps: 14, hosts: { server },
    state: () => ({ n: 0, settled: false, waiters: [], early: {} }),
    choices(w): Choice<Act>[] {
      const id = `r${w.state.n}`;
      const open = w.state.waiters.filter((x) => !x.cancelled && !x.refused && x.value === undefined);
      return [
        ...NAMES.flatMap((name) => [
          choice<Act>({ op: "wait", id, name, ms: 0 }, 2),
          choice<Act>({ op: "wait", id, name, ms: TIMER }, 2),
          choice<Act>({ op: "signal", id, name, value: `v${w.state.n}` }, 3),
        ]),
        ...open.map((x) => choice<Act>({ op: "cancel", id: x.id })),
        choice<Act>({ op: "settle", ids: w.state.waiters.filter((x) => !x.cancelled && (x.refused || x.value !== undefined)).map((x) => x.id) }, 2),
      ];
    },
    act(w, a) {
      const s = w.state;
      s.settled = a.op === "settle";
      if (a.op === "wait") {
        const x: Waiter = { id: a.id, name: a.name, ms: a.ms };
        if (s.early[a.name] !== undefined) {
          x.value = s.early[a.name];
          delete s.early[a.name];
        } else x.refused = s.waiters.some((o) => o.name === a.name && !o.cancelled && !o.refused && o.value === undefined);
        s.waiters.push(x);
      }
      if (a.op === "signal") {
        const x = s.waiters.find((o) => o.name === a.name && !o.cancelled && !o.refused && o.value === undefined);
        if (x) x.value = a.value; else s.early[a.name] = a.value;
      }
      if (a.op === "cancel") s.waiters.find((x) => x.id === a.id)!.cancelled = true;
      s.n += 1;
      w.hosts.server.send(a);
    },
    reply(_w, sent, reply) {
      if (sent.action.op === "signal") assert(reply === "true", "signal-accepted", String(reply));
    },
    check(w) {
      const { answers, alive } = w.snapshots.server;
      assert(alive, "server-alive", "the server is gone");
      for (const x of w.state.waiters) {
        const got = answers[x.id] ?? [];
        assert(got.length <= 1, "one-answer", `${x.id} got ${JSON.stringify(got)}`);
        if (x.cancelled) { assert(got.length === 0, "cancelled-is-silent", `${x.id} got ${got[0]}`); continue; }
        if (x.value === undefined && !x.refused) { assert(got.length === 0, "still-waiting", `${x.id} got ${got[0]}`); continue; }
        if (!w.state.settled) continue;
        w.collect(x.refused ? "refused" : "signaled");
        const end = x.refused ? "failed: Another call is waiting for this signal" : `signal ${x.value}`;
        const want = (x.ms ? "slept\n" : "") + end + "\n200 ready";
        assert(got[0] === want, "right-answer", `${x.id} wants ${JSON.stringify(want)}, got ${JSON.stringify(got[0] ?? null)}`);
      }
    },
  });
};
