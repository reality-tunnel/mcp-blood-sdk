// Races that the models meet only now and then, or not at all, provoked directly: `bun races.ts`.
// Ends with 1 if any was seen. The first two depend on threads in the server and do not come every
// time. The third depends only on the 250 ms between two sweeps of waiting calls, and does.
import { open, post } from "./rpc";
import { pause, startHttp } from "./server";

const server = await startHttp();
let seen = 0;
try {
  // A type that allows two streams, asked for eight at the same moment.
  const counts: number[] = [];
  for (let round = 0; round < 12; round++) {
    const streams = Array.from({ length: 8 }, () => open(server.port, "events/stream", { name: "capped.tick", arguments: {}, heartbeatMs: 1000 }, "capped.tick"));
    await pause(200);
    counts.push(streams.filter((s) => !s.over && s.got.some((m) => m.method === "notifications/events/active")).length);
    for (const s of streams) s.close();
    await pause(400);
  }
  console.log(`streams open at once on a type that allows 2, in 12 rounds: ${counts.join(" ")}`);
  if (counts.some((n) => n > 2)) seen = 1;

  // Ten tasks that wait for an answer, each with a listener, all answered at the same moment.
  let wrong = 0;
  for (let round = 0; round < 10; round++) {
    const made = await Promise.all(Array.from({ length: 10 }, (_, i) => post(server.port, "tools/call", { name: "confirm_delete", arguments: { filename: `f${i}` } }, "confirm_delete")));
    const ids: string[] = made.map((m) => m.result.taskId);
    await pause(60);
    const listeners = ids.map((id) => open(server.port, "subscriptions/listen", { notifications: { taskIds: [id] } }));
    await pause(60);
    await Promise.all(ids.map((id) => post(server.port, "tasks/update", { taskId: id, inputResponses: { confirm: { action: "accept", content: { confirm: true } } } }, id)));
    await pause(200);
    for (const l of listeners) {
      const heard = l.got.filter((m) => m.method === "notifications/tasks").map((m) => m.params.status);
      if (heard.at(-1) !== "completed") { wrong++; if (wrong <= 3) console.log(`  a listener heard: ${heard.join(", ")}`); }
      l.close();
    }
  }
  console.log(`listeners of 100 completed tasks whose last word was not "completed": ${wrong}`);
  if (wrong) seen = 1;

  // A task that waits for a signal is cancelled, and another at once waits for the same signal.
  const start = async () => (await post(server.port, "tools/call", { name: "wait_for", arguments: { signal: "s" } }, "wait_for")).result.taskId as string;
  const first = await start();
  await pause(100);
  await post(server.port, "tasks/cancel", { taskId: first }, first);
  const second = await start();
  await pause(100);
  const sent = await post(server.port, "tools/call", { name: "send_signal", arguments: { signal: "s", value: "v" } }, "send_signal");
  await pause(400);
  const end = (await post(server.port, "tasks/get", { taskId: second }, second)).result;
  const text = end.result?.content?.[0]?.text ?? "";
  console.log(`the task that waited after a cancelled one: ${end.status} ${JSON.stringify(text)}, and the signal was taken: ${sent.result?.content?.[0]?.text}`);
  if (text !== "signal v") seen = 1;
} finally {
  const code = await server.stop();
  if (code !== 0) { console.log(`the server ended with ${code}`); seen = 1; }
}
process.exit(seen);
