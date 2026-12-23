// Runs `build/probe`, which answers one JSON line with one JSON line.
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const PROBE = process.env.MCP_PROBE ?? fileURLToPath(new URL("../../build/probe", import.meta.url));

export const b64 = (s: string | Uint8Array) => Buffer.from(s as any).toString("base64");
export const text = (s: string) => Buffer.from(s, "base64").toString();

export function startProbe() {
  const p = spawn(PROBE, [], { stdio: ["pipe", "pipe", "inherit"] });
  const waiting: ((line: string) => void)[] = [];
  let rest = "";
  p.stdout!.on("data", (d) => {
    const lines = (rest + d).split("\n");
    rest = lines.pop()!;
    for (const l of lines) waiting.shift()?.(l);
  });
  p.on("exit", () => { for (const w of waiting.splice(0)) w('{"died":true}'); });
  return {
    ask(input: object): Promise<any> {
      return new Promise((done) => {
        if (p.exitCode !== null || p.signalCode !== null) return done({ died: true });
        waiting.push((l) => done(JSON.parse(l)));
        // A bigint goes out as the integer it is, which a number could not carry.
        p.stdin!.write(JSON.stringify(input, (_k, v) => (typeof v === "bigint" ? (JSON as any).rawJSON(v.toString()) : v)) + "\n");
      });
    },
    stop() { p.stdin!.end(); },
  };
}
