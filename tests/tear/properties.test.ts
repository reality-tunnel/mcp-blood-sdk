// Property tests of the SDK's pure functions, through `build/probe` (`tests/probe`).
// Run: node --test properties.test.ts
import { after } from "node:test";
import assert from "node:assert/strict";
import Ajv2020 from "ajv/dist/2020.js";
import { gen, property, type Gen } from "@anomaly/tear/pbt";
import { propTest } from "@anomaly/tear/pbt/node";
import { b64, startProbe, text } from "./probe.ts";

const probe = startProbe();
let asked = 0;
const ask0 = probe.ask; probe.ask = (i) => { asked++; return ask0(i); };
after(() => { probe.stop(); if (process.env.COUNT) console.log("probe calls:", asked); });
const RUNS = Number(process.env.RUNS ?? 300);

// ---- JSON Schema, against ajv ----

const scalar = gen.constantFrom<any>(null, true, false, 0, 1, 2, 3, -1, 1.5, 1e-10, "", "a", "b", "ab", "é");
const value: Gen<any> = gen.recursive(scalar, (self) => gen.oneOf(
  scalar,
  gen.array(self, { maxLength: 3 }),
  gen.dictionary(gen.constantFrom("a", "b", "c"), self, { maxLength: 3 }),
), { maxDepth: 2 } as any);

const count = gen.int(0, 3);
const names = gen.uniqueArray(gen.constantFrom("a", "b", "c"), { maxLength: 2 });
const pattern = gen.constantFrom("^a", "b$", "a|c", "^[ab]+$");

/** One keyword with a value, given a generator for subschemas. */
const keyword = (sub: Gen<any>): Gen<[string, any]> => gen.oneOf(
  gen.constantFrom("null", "boolean", "string", "array", "object", "number", "integer").map((t) => ["type", t]),
  gen.uniqueArray(gen.constantFrom("null", "boolean", "string", "array", "object", "number", "integer"), { minLength: 1, maxLength: 3 }).map((t) => ["type", t]),
  gen.array(value, { minLength: 1, maxLength: 3 }).map((e) => ["enum", e]),
  value.map((c) => ["const", c]),
  gen.tuple(gen.constantFrom("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"), gen.constantFrom(0, 1, 1.5, 2)),
  gen.constantFrom(1, 2, 0.5).map((m) => ["multipleOf", m]),
  gen.tuple(gen.constantFrom("minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties", "minContains", "maxContains"), count),
  pattern.map((p) => ["pattern", p]),
  gen.tuple(gen.constantFrom("allOf", "anyOf", "oneOf"), gen.array(sub, { minLength: 1, maxLength: 3 })),
  gen.tuple(gen.constantFrom("not", "if", "then", "else", "items", "contains", "additionalProperties", "propertyNames", "unevaluatedProperties", "unevaluatedItems"), sub),
  gen.dictionary(gen.constantFrom("a", "b", "c"), sub, { maxLength: 3 }).map((p) => ["properties", p]),
  gen.dictionary(pattern, sub, { maxLength: 2 }).map((p) => ["patternProperties", p]),
  gen.dictionary(gen.constantFrom("a", "b", "c"), sub, { maxLength: 2 }).map((p) => ["dependentSchemas", p]),
  gen.dictionary(gen.constantFrom("a", "b", "c"), names, { maxLength: 2 }).map((p) => ["dependentRequired", p]),
  names.map((r) => ["required", r]),
  gen.array(sub, { maxLength: 3 }).map((p) => ["prefixItems", p]),
  gen.bool().map((u) => ["uniqueItems", u]),
  // Subschemas that say which members were looked at, beside ones that ask.
  gen.tuple(gen.constantFrom("allOf", "anyOf", "oneOf"), gen.array(gen.constantFrom<any>(
    { properties: { a: {} } }, { patternProperties: { "^a": {} } }, { additionalProperties: true }, { unevaluatedProperties: false },
    { prefixItems: [true] }, { items: true }, { unevaluatedItems: false }), { minLength: 1, maxLength: 3 })),
  gen.constantFrom("#/$defs/x", "#/$defs/y", "#named").map((r) => ["$ref", r]),
) as Gen<[string, any]>;

const leaf: Gen<any> = gen.oneOf(gen.bool(), gen.constant({}));
// ajv ignores an `if` that has neither `then` nor `else`, though what it looked at still counts.
const whole = (pairs: [string, any][]) => { const s = Object.fromEntries(pairs); return "if" in s && !("then" in s) && !("else" in s) ? { ...s, then: true } : s; };
const schema: Gen<any> = gen.recursive(leaf, (self) => gen.array(keyword(self), { minLength: 1, maxLength: 4 }).map(whole), { maxDepth: 3 } as any);
const noRefs = (s: any): any => JSON.parse(JSON.stringify(s, (k, v) => (k === "$ref" ? undefined : v)));
/** A root whose references all resolve and never loop. */
const root = gen.tuple(schema, schema, schema).map(([s, x, y]) => {
  const r = typeof s === "object" ? { ...s } : { allOf: [s] };
  const dx = noRefs(x), dy = noRefs(y);
  r.$defs = { x: dx, y: typeof dy === "object" ? { ...dy, $anchor: "named" } : { $anchor: "named", not: !dy } };
  return r;
});

const ajv = new Ajv2020({ strict: false, allErrors: false });

/** Found by these tests once. */
const PINNED: [any, any][] = [
  [{ multipleOf: 2 }, 2.0000000001],
  [{ multipleOf: 1 }, 1e-10],
  [{ allOf: [{ properties: { a: {} } }, { unevaluatedProperties: false }] }, { a: 1 }],
];
const pinned = <P extends { example(v: any): P }>(p: P) => PINNED.reduce((q, e) => q.example(e), p);
/** Where ajv is the one that departs from 2020-12, so it cannot judge. It does not count what `contains`
 *  matched as evaluated. It counts the items a subschema would have looked at when that subschema did not
 *  apply or did not match: `{unevaluatedItems: false, dependentSchemas: {a: {prefixItems: [false]}}}` and
 *  `{unevaluatedItems: false, anyOf: [{properties: {a: false}}, {prefixItems: [false]}]}` both accept `[1]`.
 *  And `{contains: false}` refuses `[]`, as it should, but `{contains: false, prefixItems: [false]}` accepts it. */
const ajvDiffers = (s: string) => (s.includes('"unevaluatedItems"') && /"(contains|dependentSchemas|anyOf|oneOf|if|not)"/.test(s))
  || (s.includes('"unevaluatedProperties"') && s.includes('"dependentSchemas"'))
  || (s.includes('"contains"') && /"prefixItems":\[[^\]]*false/.test(s));

propTest("a schema accepts what the reference validator accepts", { maxRuns: RUNS * 10 }, pinned(property(root, value, async (s, v, cx) => {
  let want: boolean;
  try { want = ajv.validate(s, v) as boolean; ajv.removeSchema(s); } catch { cx.assume(false); return; }
  const spelled = JSON.stringify(s);
  cx.assume(!ajvDiffers(spelled));
  const got = await probe.ask({ op: "schema", schema: s, value: v });
  assert.deepEqual({ valid: got.valid, unusable: got.unusable }, { valid: want, unusable: undefined }, `${JSON.stringify(s)} on ${JSON.stringify(v)}: ${got.why ?? ""}`);
  if (!want) assert.ok(got.why, "a refusal says why");
})));

// The same, with only the keywords that record or ask which members were looked at.
const member = gen.constantFrom("a", "b");
const lookedAt = (sub: Gen<any>): Gen<[string, any]> => gen.oneOf(
  gen.dictionary(member, sub, { minLength: 1, maxLength: 2 }).map((p) => ["properties", p]),
  gen.tuple(gen.constantFrom("additionalProperties", "unevaluatedProperties", "unevaluatedProperties", "items", "unevaluatedItems", "unevaluatedItems", "not", "if", "then", "else"), sub),
  gen.tuple(gen.constantFrom("allOf", "anyOf", "oneOf"), gen.array(sub, { minLength: 1, maxLength: 3 })),
  gen.array(sub, { minLength: 1, maxLength: 2 }).map((p) => ["prefixItems", p]),
  gen.dictionary(member, sub, { minLength: 1, maxLength: 2 }).map((p) => ["dependentSchemas", p]),
  gen.constantFrom("#/$defs/x", "#named").map((r) => ["$ref", r]),
) as Gen<[string, any]>;
const looking: Gen<any> = gen.recursive(leaf, (self) => gen.array(lookedAt(self), { minLength: 1, maxLength: 3 }).map(whole), { maxDepth: 3 } as any);
const lookingRoot = gen.tuple(looking, looking, looking).map(([s, x, y]) => ({ ...(typeof s === "object" ? s : { allOf: [s] }), $defs: { x: noRefs(x), y: { allOf: [noRefs(y)], $anchor: "named" } } }));
const members = gen.oneOf(gen.dictionary(member, gen.constantFrom(1, "x"), { maxLength: 2 }), gen.array(gen.constantFrom(1, "x"), { maxLength: 3 }));

propTest("what a subschema looked at counts only where 2020-12 says", { maxRuns: RUNS * 10 }, pinned(property(lookingRoot, members, async (s, v, cx) => {
  let want: boolean;
  try { want = ajv.validate(s, v) as boolean; ajv.removeSchema(s); } catch { cx.assume(false); return; }
  cx.assume(!ajvDiffers(JSON.stringify(s)));
  const got = await probe.ask({ op: "schema", schema: s, value: v });
  assert.deepEqual({ valid: got.valid, unusable: got.unusable }, { valid: want, unusable: undefined }, `${JSON.stringify(s)} on ${JSON.stringify(v)}: ${got.why ?? ""}`);
})));

// ---- Headers ----

const headerText = gen.oneOf(gen.string({ maxLength: 12 }), gen.stringOf(gen.constantFrom("a", " ", "\t", "=", "?", "é", "\n", "\u007f", "=?base64?", "?=", "eA==", "\u{1F600}"), { maxLength: 6 }))
  .filter((s) => (s as any).isWellFormed());

propTest("a header value comes back as it was sent, and is sent as visible ASCII", { maxRuns: RUNS }, property(headerText, async (s) => {
  const got = await probe.ask({ op: "header", text: b64(s) });
  assert.equal(got.refused, undefined);
  assert.equal(text(got.back), s);
  assert.match(got.sent, /^[\x20-\x7e]*$/);
  assert.equal(got.sent.trim(), got.sent, "a header loses its outer spaces on the way");
}));

propTest("the server accepts the Mcp-Name a client sends", { maxRuns: RUNS }, property(headerText, async (s) => {
  assert.deepEqual(await probe.ask({ op: "name", name: s }), { server: "" });
}));

const mirrorable = gen.record({ type: gen.constantFrom("string", "integer", "boolean", "number", "object"), header: gen.option(gen.constantFrom("A", "B", "a", "X-1", "bad name", "")) });
const argValue = gen.oneOf(headerText, gen.bool(), gen.int(-3, 3), gen.constantFrom<any>(null, 1.5, 1e21, 2 ** 53, -(2 ** 53), 9007199254740991, 1.0, [], {}));
const mirrorCase = gen.tuple(gen.dictionary(gen.constantFrom("p", "q", "r"), mirrorable, { maxLength: 3 }), gen.dictionary(gen.constantFrom("p", "q", "r", "s"), argValue, { maxLength: 4 }), gen.bool());

propTest("the server accepts the Mcp-Param headers a client sends", { maxRuns: RUNS }, property(mirrorCase, async ([props, args, nest]) => {
  const properties = Object.fromEntries(Object.entries(props).map(([k, p]) => [k, p.header === null ? { type: p.type } : { type: p.type, "x-mcp-header": p.header }]));
  const s = nest ? { type: "object", properties: { o: { type: "object", properties } } } : { type: "object", properties };
  const a = nest ? { o: args } : args;
  const got = await probe.ask({ op: "mirror", schema: s, args: a });
  const marked = Object.values(props).filter((p) => p.header !== null);
  const token = /^[A-Za-z0-9!#$%&'*+.^_`|~-]+$/;
  const lower = marked.map((p) => p.header!.toLowerCase());
  const bad = marked.some((p) => !token.test(p.header!) || !["string", "integer", "boolean"].includes(p.type)) || new Set(lower).size !== lower.length;
  assert.equal(got.bad !== undefined, bad, JSON.stringify(got));
  if (bad || got.unsendable !== undefined) return;
  assert.equal(got.server, "", JSON.stringify(got.headers));
  for (const [name, v] of got.headers) { assert.match(name, /^Mcp-Param-/); assert.match(v, /^[\x20-\x7e]*$/); }
}));

// ---- JSON-RPC ----

const id = gen.oneOf(gen.int(-2, 2), gen.constantFrom<any>("a", "", "1", 'q"\\', "line\nbreak", 9007199254740993n, 1.5, 1e3, null, true, [], {}));
const method = gen.constantFrom<any>("tools/call", "", "a\nb", "é", 7, null);
const params = gen.oneOf(gen.constantFrom<any>(undefined, null, 1, "x", []), gen.dictionary(gen.constantFrom("a", "b\n", "_meta"), value, { maxLength: 3 }));
const big = (k: string, v: any) => (typeof v === "bigint" ? JSON.rawJSON(v.toString()) : v);
declare global { interface JSON { rawJSON(s: string): any } }

const message = gen.record({ jsonrpc: gen.constantFrom<any>("2.0", "2.0", "2.0", "1.0", 2, undefined), id: gen.option(id, { none: undefined } as any), method, params, pretty: gen.bool() });

propTest("a message is read as JSON-RPC says, and what is written is one line that reads back", { maxRuns: RUNS }, property(message, async ({ pretty, ...m }) => {
  const raw = JSON.stringify(m, big, pretty ? 2 : 0);
  const got = await probe.ask({ op: "parse", bytes: b64(raw) });
  const idOk = m.id === undefined || typeof m.id === "string" || typeof m.id === "bigint" || Number.isInteger(m.id);
  const paramsOk = m.params == null || (typeof m.params === "object" && !Array.isArray(m.params));
  const ok = idOk && m.jsonrpc === "2.0" && typeof m.method === "string" && paramsOk;
  const idText = m.id === undefined ? undefined : JSON.stringify(m.id, big);
  if (!ok) {
    assert.equal(got.kind, "bad", raw);
    assert.equal(got.id, idOk ? idText : undefined);
    assert.equal(got.code, !idOk || m.jsonrpc !== "2.0" || typeof m.method !== "string" ? -32600 : -32602);
    assert.ok(!got.line.includes("\n"));
    const back = JSON.parse(got.line);
    assert.equal(back.error.code, got.code);
    assert.equal(JSON.stringify(back.id), idOk && m.id !== undefined ? JSON.stringify(JSON.parse(idText!)) : undefined);
    return;
  }
  assert.equal(got.kind, m.id === undefined ? "notification" : "request", raw);
  assert.equal(got.method, m.method);
  assert.deepEqual(JSON.parse(got.params), m.params ?? null);
  if (m.id === undefined) {
    assert.ok(!got.line.includes("\n") && !got.line.includes("\r"));
    assert.deepEqual(JSON.parse(got.line), { jsonrpc: "2.0", method: m.method, params: m.params ?? {} });
    return;
  }
  assert.equal(got.id, idText);
  for (const line of [got.result, got.error]) assert.ok(!line.includes("\n") && !line.includes("\r"), line);
  assert.equal(got.result, `{"jsonrpc":"2.0","id":${idText},"result":${JSON.stringify(m.params ?? {})}}`);
  const e = JSON.parse(got.error);
  assert.deepEqual(e.error, { code: -32602, message: m.method, data: m.params ?? null });
}));

propTest("bytes that are not a message are refused, never fatal", { maxRuns: RUNS }, property(gen.bytes({ maxLength: 40 }), gen.string({ maxLength: 30 }), async (bytes, s) => {
  for (const input of [b64(bytes), b64(s), b64("{" + s), b64(`{"jsonrpc":"2.0","id":1,"method":"m","params":{"a":${s}}}`)]) {
    const got = await probe.ask({ op: "parse", bytes: input });
    assert.ok(["bad", "request", "notification"].includes(got.kind), JSON.stringify(got));
  }
}));

const spaced = gen.record({ v: gen.dictionary(gen.constantFrom("a", "b\n", "c\r"), value, { maxLength: 3 }), indent: gen.int(0, 2), eol: gen.constantFrom("\n", "\r\n", "\r"), id: gen.constantFrom("1", '"a"'), method: gen.constantFrom("m", "a\nb", "a\rb") });

propTest("raw JSON with line breaks is still sent as one line with the same meaning", { maxRuns: RUNS }, property(spaced, async ({ v, indent, eol, id, method }) => {
  const raw = JSON.stringify(v, null, indent).replaceAll("\n", eol);
  const got = await probe.ask({ op: "lines", raw, id, method });
  for (const line of Object.values<string>(got)) assert.doesNotMatch(line, /[\r\n]/);
  assert.deepEqual(JSON.parse(got.result), { jsonrpc: "2.0", id: JSON.parse(id), result: v });
  assert.deepEqual(JSON.parse(got.notification), { jsonrpc: "2.0", method, params: v });
  assert.deepEqual(JSON.parse(got.error), { jsonrpc: "2.0", id: JSON.parse(id), error: { code: -32602, message: method, data: v } });
}));

// Each type as the specification spells it, with every optional member present or absent.
const opt = <T>(g: Gen<T>) => gen.option(g, { none: undefined } as any);
const str = gen.constantFrom("x", "é", "a\nb", "\u2028", '"');
const strip = (v: any): any => JSON.parse(JSON.stringify(v));
const icons = opt(gen.array(gen.record({ src: str, mimeType: opt(str), sizes: opt(gen.array(str, { minLength: 1, maxLength: 2 })), theme: opt(str) }), { minLength: 1, maxLength: 2 }));
const meta = opt(gen.dictionary(str, value, { maxLength: 2 }));
const annotations = opt(gen.record({ audience: opt(gen.uniqueArray(gen.constantFrom("user", "assistant"), { minLength: 1 })), priority: opt(gen.constantFrom(0, 0.5, 1)), lastModified: opt(str) }));
// What this SDK knows of MCP Apps, and a member that it does not.
const domains = opt(gen.array(gen.constantFrom("https://a.example", "wss://*.b.example:1"), { minLength: 1, maxLength: 2 }));
const some = (v: any) => (v && Object.values(v).every((m) => m === undefined) ? undefined : v);
const device = opt(gen.constant({}));
const withUi = (ui: Gen<any>) => gen.oneOf(meta, gen.record({ ui, other: opt(value) }));
const toolUi = gen.record({ resourceUri: opt(gen.constant("ui://x/y")), visibility: opt(gen.constantFrom([], ["model"], ["app"])), entrypoints: opt(value) });
const pageUi = gen.record({
  csp: gen.record({ connectDomains: domains, resourceDomains: domains, frameDomains: domains, baseUriDomains: domains }).map(some),
  permissions: gen.record({ camera: device, microphone: device, geolocation: device, clipboardWrite: device }).map(some),
  domain: opt(str), prefersBorder: opt(gen.bool()), preferredDisplayMode: opt(value),
});
const blob = gen.bytes({ maxLength: 5 }).map(b64);
const resource = { uri: str, name: str, title: opt(str), description: opt(str), mimeType: opt(str), size: opt(gen.constantFrom(0, 1, 2 ** 40)), annotations, icons, _meta: withUi(pageUi) };
const contents = gen.oneOf(gen.record({ uri: str, mimeType: opt(str), text: str, _meta: withUi(pageUi) }), gen.record({ uri: str, mimeType: opt(str), blob, _meta: withUi(pageUi) }));
const content = gen.oneOf(
  gen.record({ type: gen.constant("text"), text: gen.oneOf(str, gen.constant("")), annotations, _meta: meta }),
  gen.record({ type: gen.constantFrom("image", "audio"), data: blob, mimeType: str, annotations, _meta: meta }),
  gen.record({ type: gen.constant("resource_link"), ...resource }),
  gen.record({ type: gen.constant("resource"), resource: contents, annotations, _meta: meta }),
);
const shapes: Record<string, Gen<any>> = {
  tool: gen.record({
    name: str, title: opt(str), description: opt(str), inputSchema: gen.constantFrom<any>({ type: "object" }, { type: "object", properties: { a: { type: "string" } } }),
    outputSchema: opt(gen.constant({ type: "object" })),
    annotations: opt(gen.record({ title: opt(str), readOnlyHint: opt(gen.bool()), destructiveHint: opt(gen.bool()), idempotentHint: opt(gen.bool()), openWorldHint: opt(gen.bool()) })),
    icons, _meta: withUi(toolUi),
  }),
  resource: gen.record(resource),
  template: gen.record({ uriTemplate: str, name: str, title: opt(str), description: opt(str), mimeType: opt(str), annotations, icons, _meta: meta }),
  prompt: gen.record({ name: str, title: opt(str), description: opt(str), arguments: opt(gen.array(gen.record({ name: str, title: opt(str), description: opt(str), required: opt(gen.constant(true)) }), { minLength: 1, maxLength: 2 })), icons, _meta: meta }),
  content, contents,
  tool_result: gen.record({ content: gen.array(content, { maxLength: 3 }), structuredContent: opt(gen.dictionary(str, value, { maxLength: 2 })), isError: opt(gen.constant(true)) }),
  prompt_result: gen.record({ description: opt(str), messages: gen.array(gen.record({ role: gen.constantFrom("user", "assistant"), content }), { maxLength: 2 }) }),
  error: gen.record({ code: gen.constantFrom(-32602, 0, 7), message: str, data: opt(value.filter((v) => v !== null)) }),
};

for (const [what, shape] of Object.entries(shapes)) {
  propTest(`a ${what} read from JSON is written back the same`, { maxRuns: RUNS }, property(shape, async (v) => {
    const want = strip(v);
    assert.deepEqual(await probe.ask({ op: "trip", what, value: want }), want);
  }));
}

// What a server sends is not to be trusted: any member may be of any kind or size.
const odd = gen.oneOf(value, gen.constantFrom<any>(9223372036854775807n, -9223372036854775808n, 18446744073709551616n, 1e308, -1, 1.5, "", [], {}, [[]], "!!not base64!!"));
const anyShape = gen.oneOf(Object.entries(shapes).map(([what, g]) => g.map((v) => ({ what, v }))));

propTest("a message with members of the wrong kind is read as far as it goes, never fatal", { maxRuns: RUNS * 3 }, property(anyShape, gen.int(0, 12), odd, gen.int(0, 12), odd, async ({ what, v: whole }, at, v, at2, v2) => {
  const base = strip(whole);
  const put = (o: any, i: number, x: any) => { const keys = Object.keys(o); if (keys.length) o[keys[i % keys.length]] = x; };
  put(base, at, v);
  const inner = Object.values(base).find((m) => m && typeof m === "object" && !Array.isArray(m));
  put(inner ?? base, at2, v2);
  const got = await probe.ask({ op: "trip", what, value: base });
  assert.equal(got?.died, undefined, JSON.stringify(base, big));
}));

// ---- Server-sent events ----

const eol = gen.constantFrom("\n", "\r\n", "\r");
const dataLine = gen.constantFrom("", "a", " b", "é", "{\"x\":1}", "data: ", ":", "\u{1F600}");
const event = gen.record({ data: gen.array(dataLine, { maxLength: 3 }), space: gen.bool(), noise: gen.array(gen.constantFrom(": keep-alive", "event: message", "id: 7", "retry: 5", "datax: no", "data", ""), { maxLength: 2 }) });
const stream = gen.tuple(gen.array(gen.tuple(event, eol), { maxLength: 4 }), gen.array(gen.int(0, 60), { maxLength: 8 }));

propTest("events are the same however the stream is cut", { maxRuns: RUNS * 2 }, property(stream, async ([events, cuts]) => {
  let raw = "";
  const want: string[] = [];
  for (const [e, nl] of events) {
    let lines = e.data.map((d) => (e.space ? "data: " : d.startsWith(" ") ? "data: " : "data:") + d);
    // A line that is only `data` is a data line too, and an empty line would end the event early.
    const noise = e.noise.filter((n) => n !== "" && n !== "data");
    lines = [...noise, ...lines];
    raw += lines.map((l) => l + nl).join("") + nl;
    if (e.data.length) want.push(e.data.join("\n"));
  }
  const bytes = Buffer.from(raw);
  const at = [...new Set(cuts.map((c) => Math.min(c, bytes.length)))].sort((a, b) => a - b);
  const chunks: string[] = [];
  let from = 0;
  for (const c of [...at, bytes.length]) { chunks.push(b64(bytes.subarray(from, c))); from = c; }
  const whole = await probe.ask({ op: "events", chunks: [b64(bytes)] });
  const cut = await probe.ask({ op: "events", chunks });
  assert.deepEqual(whole.events.map(text), want, JSON.stringify(raw));
  assert.deepEqual(cut.events, whole.events, JSON.stringify(raw) + " cut at " + at);
}));
