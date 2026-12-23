// The bench server on the official TypeScript SDK.
import { serve } from '@hono/node-server';
import { createMcpHonoApp } from '@modelcontextprotocol/hono';
import { createMcpHandler, McpServer } from '@modelcontextprotocol/server';
import * as z from 'zod/v4';

const inputSchema = z.object({ a: z.number().int(), b: z.number().int() });
const text = ({ a, b }) => ({ content: [{ type: 'text', text: String(a + b) }] });

function build() {
  const s = new McpServer({ name: 'bench', version: '1.0.0' });
  s.registerTool('add', { description: 'Adds two integers', inputSchema }, async args => text(args));
  s.registerTool('wait', { description: 'Waits 100 ms, then adds', inputSchema }, async args => {
    await new Promise(r => setTimeout(r, 100));
    return text(args);
  });
  return s;
}

const handler = createMcpHandler(build, { responseMode: 'json' });
const app = createMcpHonoApp();
app.all('/mcp', c => handler.fetch(c.req.raw));
serve({ fetch: app.fetch, port: Number(process.argv[2]), hostname: '127.0.0.1' });
