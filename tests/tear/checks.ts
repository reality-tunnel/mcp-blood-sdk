// Single checks against the real server that are no model: each prints what it saw and ends with 1
// if that is wrong. Run: bun checks.ts stop | threads | many | backlog | challenges
import { execFileSync } from "node:child_process";
import { readdirSync } from "node:fs";
import { connect } from "node:net";
import { control, receiver, secretOf, subscribe } from "./receiver";
import { post } from "./rpc";
import { call, pause, request, startHttp, until } from "./server";

const progress = { progressToken: "p" };

/** SIGTERM while a handler runs that ends as soon as `Context.cancelled` says so, which is after `drain_ms`: 2 s. */
async function stop(): Promise<boolean> {
  const s = await startHttp();
  s.ask(call("c", "test_wait_for_cancel", {}));
  await pause(100);
  const from = performance.now();
  process.kill(s.pid, "SIGTERM");
  const ended = await until(() => !s.alive, 30_000);
  console.log(ended ? `stop: ended ${Math.round(performance.now() - from)} ms after SIGTERM` : "stop: still running 30 s after SIGTERM, the handler was never told");
  await s.stop();
  return ended;
}

/** Clients that leave in the middle of calls, round after round: threads and descriptors level off. */
async function threads(): Promise<boolean> {
  const s = await startHttp();
  const count = () => process.platform === "linux" ? { descriptors: readdirSync(`/proc/${s.pid}/fd`).length, threads: readdirSync(`/proc/${s.pid}/task`).length } : ({
    descriptors: execFileSync("lsof", ["-a", "-p", String(s.pid), "-d", "0-9999"]).toString().trim().split("\n").length - 1,
    threads: execFileSync("ps", ["-M", "-p", String(s.pid)]).toString().trim().split("\n").length - 1,
  });
  const seen: ReturnType<typeof count>[] = [];
  for (let round = 0; round < 5; round++) {
    const all = Array.from({ length: 30 }, (_, i) => {
      const c = connect(s.port, "127.0.0.1");
      c.on("error", () => {});
      c.write(request(s.port, call(`r${round}x${i}`, ["test_tool_with_progress", "wait_twice", "wait_for"][i % 3], i % 3 === 2 ? { signal: `s${round}x${i}` } : { ms: 10 }, progress)));
      return c;
    });
    await pause(30);
    for (const c of all) c.destroy();
    await pause(1200);
    seen.push(count());
  }
  console.log("threads:", seen.map((c) => `${c.threads} threads, ${c.descriptors} descriptors`).join("; "));
  const code = await s.stop();
  return code === 0 && seen[4].threads <= seen[1].threads && seen[4].descriptors <= seen[1].descriptors;
}

/** More connections than `max_connections`, one batch after another and ended in every way: none stays counted. */
async function many(): Promise<boolean> {
  const s = await startHttp();
  let refused = 0;
  for (let batch = 0; batch < 130; batch++) {
    const all = Array.from({ length: 80 }, (_, i) => {
      const c = connect(s.port, "127.0.0.1");
      c.on("error", () => {});
      c.on("data", (d) => { if (d.toString().startsWith("HTTP/1.1 503")) refused += 1; });
      const id = `b${batch}x${i}`;
      if (i % 4 === 0) c.write(request(s.port, call(id, "test_simple_text", {})));
      if (i % 4 === 1) c.write(request(s.port, call(id, "wait_for", { signal: id, timeout: 60_000 })));
      if (i % 4 === 2) c.write(request(s.port, call(id, "test_tool_with_logging", {})).subarray(0, 100 + i));
      return c;
    });
    await pause(15);
    for (const c of all) c.destroy();
    await pause(10);
  }
  await pause(500);
  s.ask(call("last", "test_simple_text", {}));
  const answered = await until(() => s.answers.has("last"), 30_000);
  console.log(`many: 10400 connections, ${refused} refused with 503, a call afterwards ${answered ? "was answered" : "got no answer"}`);
  const code = await s.stop();
  return answered && refused === 0 && code === 0;
}

/** An endpoint that is down while 100 messages and more pile up for it. Once it is back it gets every event, once. */
async function backlog(): Promise<boolean> {
  process.env.MCP_TICK_MS = process.env.MCP_BACKLOG_TICK_MS ?? "5";
  const s = await startHttp();
  let down = true;
  const taken: number[] = [];
  const held = new Set<number>();
  let gaps = 0;
  const ends = await receiver((d) => {
    const count = d.body.data?.count;
    if (!Number.isSafeInteger(count)) gaps++;
    else if (down) held.add(count);
    else taken.push(count);
    void d.answer(down ? "fail" : "ok");
  });
  await control(s.port, "allow_callback_origin", { origin: ends.base });
  await control(s.port, "webhook_retry", { op: "configure", url: `${ends.base}/b`, maxAttempts: 1000, maxElapsedMs: 60_000, retryGapMs: 200 });
  await subscribe(s.port, `${ends.base}/b`, secretOf(1));
  // However long it takes, the outbox has to be full, and then to move on by so much. For at least as long as below, so
  // that the endpoint is down and up for a while on a quick machine too.
  await pause(3000);
  await until(() => held.size >= 100, 30_000);
  down = false;
  const first = Math.min(...held);
  await pause(4000);
  await until(() => taken.length > 400 && Math.max(...taken) - first > 400 && [...held].every((n) => taken.includes(n)), 30_000);
  const seen = new Set(taken);
  const last = Math.max(...taken);
  // The newest may still be on their way.
  const missing = Array.from({ length: Math.max(0, last - 100 - first) }, (_, i) => first + i).filter((n) => !seen.has(n));
  const lost = [...held].filter((n) => !seen.has(n));
  console.log(`backlog: ${held.size} piled up, then ${taken.length} came, ${taken.length - seen.size} of them twice, ${missing.length} never, ${gaps} gaps, ${lost.length} held but lost, counts ${first} to ${last}`);
  ends.close();
  const code = await s.stop();
  return code === 0 && held.size >= 100 && last - first > 400 && taken.length === seen.size && missing.length === 0 && gaps === 0 && lost.length === 0;
}

/** Endpoints that never answer their challenge hold requests up, but not the server, and only so many. */
async function challenges(): Promise<boolean> {
  const s = await startHttp();
  const ends = await receiver(() => {}, () => false);
  await control(s.port, "allow_callback_origin", { origin: ends.base });
  const all = Array.from({ length: 80 }, (_, i) => subscribe(s.port, `${ends.base}/c${i}`, secretOf(i), null, 60_000));
  let ended = 0;
  for (const one of all) void one.then((r) => { if (r.error?.message.includes("could not be verified")) ended++; });
  await pause(300);
  const other = await post(s.port, "tools/call", { name: "test_simple_text", arguments: {} }, "test_simple_text");
  // It was answered while they were still held up, and not after they had failed.
  const before = ended;
  const how = (await Promise.all(all)).map((r) => r.error?.message ?? "accepted");
  const refused = how.filter((m) => m.startsWith("Too many callback checks")).length;
  const failed = how.filter((m) => m.includes("could not be verified")).length;
  console.log(`challenges: of 80 stalled, ${failed} failed and ${refused} were refused; ${before} had failed when another call was answered`);
  ends.close();
  const code = await s.stop();
  return code === 0 && !!other.result && before === 0 && refused === 20 && failed === 60;
}

const which = process.argv[2];
const ok = which === "stop" ? await stop() : which === "threads" ? await threads() : which === "many" ? await many() : which === "backlog" ? await backlog() : which === "challenges" ? await challenges() : (console.log("usage: bun checks.ts stop | threads | many | backlog | challenges"), false);
process.exit(ok ? 0 : 1);
