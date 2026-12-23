// Requests with any method, and requests that stay open, for the models of tasks and events.
const CAPABILITIES = {
  elicitation: { form: {} },
  extensions: { "io.modelcontextprotocol/tasks": {}, "io.modelcontextprotocol/events": {} },
};
const META = {
  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
  "io.modelcontextprotocol/clientCapabilities": CAPABILITIES,
};

let next = 1;

const send = (port: number, method: string, params: Record<string, unknown>, name: string, signal: AbortSignal) => {
  const id = next++;
  return fetch(`http://127.0.0.1:${port}/mcp`, {
    method: "POST",
    signal,
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "MCP-Protocol-Version": "2026-07-28",
      "Mcp-Method": method,
      ...(name ? { "Mcp-Name": name } : {}),
    },
    body: JSON.stringify({ jsonrpc: "2.0", id, method, params: { ...params, _meta: META } }),
  });
};

const messages = (text: string): any[] =>
  text.split("\n").filter((l) => l.startsWith("data: ")).map((l) => JSON.parse(l.slice(6)));

/** Sends one request and resolves to its answer, or to `{ error }` when there is none in `ms`. */
export async function post(port: number, method: string, params: Record<string, unknown>, name = "", ms = 4000): Promise<any> {
  try {
    const r = await send(port, method, params, name, AbortSignal.timeout(ms));
    const text = await r.text();
    if (!(r.headers.get("content-type") ?? "").includes("text/event-stream")) return JSON.parse(text);
    return messages(text).find((m) => m.id !== undefined) ?? { error: { code: 0, message: "no answer on the stream" } };
  } catch (e) {
    return { error: { code: 0, message: `no answer: ${e}` } };
  }
}

export interface Stream {
  /** Everything received so far, in order. */
  readonly got: any[];
  /** The stream ended, by either side. */
  readonly over: boolean;
  close(): void;
}

/** Sends a request whose answer is a stream of messages. */
export function open(port: number, method: string, params: Record<string, unknown>, name = ""): Stream {
  const stop = new AbortController();
  const s = { got: [] as any[], over: false, close: () => stop.abort() };
  (async () => {
    try {
      const r = await send(port, method, params, name, stop.signal);
      if (!(r.headers.get("content-type") ?? "").includes("text/event-stream")) {
        s.got.push(JSON.parse(await r.text()));
        return;
      }
      let rest = "";
      const text = new TextDecoder();
      for await (const piece of r.body as unknown as AsyncIterable<Uint8Array>) {
        const parts = (rest + text.decode(piece, { stream: true })).split("\n\n");
        rest = parts.pop()!;
        for (const p of parts) s.got.push(...messages(p));
      }
    } catch {
      // Closed by us, or the server went away: `over` says so.
    } finally {
      s.over = true;
    }
  })();
  return s;
}
