// Exercise real retention loss, without a synthetic gap or a fabricated cursor.
// The fixture writes seven events every tick. Hold the endpoint down until
// its subscription cursor falls out of the log, then verify both wire signals.
import { control, receiver, secretOf, subscribe } from "./receiver";
import { post } from "./rpc";
import { pause, startHttp, until } from "./server";

process.env.MCP_TICK_MS = "5";
const server = await startHttp();
const secret = secretOf(1);
let down = true;
let gap = "";
let after = 0;
const held = new Set<number>();
const endpoint = await receiver((d) => {
  if (down) {
    if (d.body.name === "clock.tick") held.add(d.body.data.count);
  } else if (d.signed(secret)) {
    if (d.body.type === "gap") gap = d.body.cursor;
    else if (d.body.name === "clock.tick") after = Math.max(after, d.body.data.count);
  }
  void d.answer(down ? "fail" : "ok");
});

try {
  const url = endpoint.base + "/evict";
  await control(server.port, "allow_callback_origin", { origin: endpoint.base });
  await control(server.port, "webhook_retry", { op: "configure", url, maxAttempts: 1000, maxElapsedMs: 120_000, retryGapMs: 1000 });
  const subscription = await subscribe(server.port, url, secret);
  const cursor = subscription.result?.cursor;
  if (!cursor || subscription.result.truncated) throw new Error(JSON.stringify(subscription));
  let truncated = false;
  for (const end = performance.now() + 60_000; performance.now() < end;) {
    await pause(500);
    const reply = await post(server.port, "events/poll", { name: "clock.tick", cursor, maxEvents: 1 }, "clock.tick");
    if (!reply.result) throw new Error(JSON.stringify(reply));
    if (reply.result.truncated && reply.result.cursor !== cursor) {
      truncated = true;
      break;
    }
  }
  down = false;
  const resumed = await until(() => !!gap && gap !== cursor && after > 100, 30_000);
  console.log(`eviction: held ${held.size}, old cursor ${cursor}, poll truncated=${truncated}, signed gap cursor ${gap}, newest count ${after}`);
  if (!truncated || !resumed || !held.size) throw new Error("retention loss was not reported on both transports");
} finally {
  endpoint.close();
  if (await server.stop() !== 0) throw new Error("server failed to stop");
}
