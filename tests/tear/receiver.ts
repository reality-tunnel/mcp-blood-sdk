// An endpoint for webhooks that answers as it is told to, and notes what it is sent.
import { createHmac } from "node:crypto";
import { createServer, type Server, type ServerResponse } from "node:http";
import { post } from "./rpc";

export type Mode = "ok" | "slow" | "fail" | "cut" | "gone" | "hang";
export interface Delivery { path: string; id: string; subscription: string; body: any; at: number; /** When it was signed, in whole seconds, as its header says. */ stamp: number; signed: (secret: string) => boolean; answer: (mode: Mode) => Promise<void> }

const pause = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export async function receiver(got: (d: Delivery) => void, challenged: (path: string) => boolean = () => true) {
  const server: Server = createServer(async (q, s: ServerResponse) => {
    const parts: Buffer[] = [];
    try { for await (const d of q) parts.push(d); } catch { return; }
    const raw = Buffer.concat(parts);
    const body = JSON.parse(raw.toString());
    const reply = (status: number, value: object = {}) => s.writeHead(status, { "Content-Type": "application/json" }).end(JSON.stringify(value));
    if (body.type === "verification") { if (challenged(q.url!)) reply(200, { challenge: body.challenge }); return; }
    const h = q.headers as Record<string, string>;
    got({
      path: q.url!, id: h["webhook-id"], subscription: h["x-mcp-subscription-id"], body, at: performance.now(), stamp: Number(h["webhook-timestamp"]),
      signed(secret) {
        const sum = createHmac("sha256", Buffer.from(secret.slice(6), "base64")).update(`${h["webhook-id"]}.${h["webhook-timestamp"]}.`).update(raw).digest("base64");
        return (h["webhook-signature"] ?? "").split(" ").includes(`v1,${sum}`);
      },
      async answer(mode) {
        if (mode === "slow") await pause(60);
        if (mode === "ok" || mode === "slow") reply(200);
        if (mode === "fail") reply(503);
        if (mode === "gone") reply(410);
        if (mode === "cut") q.socket.destroy();
      },
    });
  }).listen(0, "127.0.0.1");
  await new Promise((r) => server.once("listening", r));
  const base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
  return { base, close() { server.closeAllConnections(); server.close(); } };
}

export const secretOf = (n: number) => `whsec_${Buffer.from(`a secret of 24 bytes ${String(n).padStart(6, "0")}`).toString("base64")}`;

export const control = async (port: number, name: string, args: object) => {
  const tool = `events_conformance_${name}`;
  const r = await post(port, "tools/call", { name: tool, arguments: args }, tool);
  if (!r.result || r.result.isError) throw new Error(`${name}: ${JSON.stringify(r)}`);
};

export const subscribe = (port: number, url: string, secret: string, cursor: string | null = null, ms = 4000) =>
  post(port, "events/subscribe", { name: "clock.tick", arguments: {}, delivery: { mode: "webhook", url, secret }, cursor }, "clock.tick", ms);
export const unsubscribe = (port: number, url: string) =>
  post(port, "events/unsubscribe", { name: "clock.tick", arguments: {}, delivery: { url } }, "clock.tick");
