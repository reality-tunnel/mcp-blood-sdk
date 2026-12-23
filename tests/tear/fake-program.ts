// A server program that does only what `pipe.tear.ts` tells it to, over the socket named in its arguments.
// It reports its pid and every line it reads, and writes, exits or turns stubborn on command.
import { writeSync } from "node:fs";
import { connect } from "node:net";

const control = connect(process.argv[2]);
const tell = (m: object) => control.write(JSON.stringify(m) + "\n");
let stubborn = false;

control.on("connect", () => tell({ pid: process.pid }));
control.on("error", () => process.exit(0));
control.on("close", () => process.exit(0));

// Whole characters, however the bytes arrive.
control.setEncoding("utf8");
process.stdin.setEncoding("utf8");

let said = "";
control.on("data", (d) => {
  const lines = (said + d).split("\n");
  said = lines.pop()!;
  for (const l of lines) {
    const m = JSON.parse(l);
    if (m.write !== undefined) writeSync(1, m.write);
    if (m.stubborn) { stubborn = true; process.on("SIGTERM", () => {}); }
    if (m.exit !== undefined) process.exit(m.exit);
  }
});

let heard = "";
process.stdin.on("data", (d) => {
  const lines = (heard + d).split("\n");
  heard = lines.pop()!;
  for (const line of lines) tell({ line });
});
process.stdin.on("end", () => { if (!stubborn) process.exit(0); });
