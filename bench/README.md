# Benchmark

The same small server on four SDKs: `add` answers at once, and `wait` sleeps for 100 ms first. Each uses its SDK's own way of serving stateless HTTP with JSON answers. `just bench` builds and runs everything. You need Go, Rust and Node.js.

Measured on 2026-12-22 on an Apple M2 with 8 cores, macOS 26.6, on battery, with other programs open. Blood 0.0.19, Go SDK 1.9.1 (Go 1.27.3), rmcp 3.17.0 (Rust 1.99.1), TypeScript SDK 2.6.0 (Node 24.22.2).

| | Blood | Go | Rust | TypeScript |
|---|---|---|---|---|
| `add`, 1 connection, requests/s | **29,658** | 9,502 | 16,230 | 7,691 |
| `add`, 64 connections, requests/s | **136,226** | 22,807 | 72,184 | 9,889 |
| p50 / p99, ms | 0.5 / **1.1** | 0.8 / 15.8 | 0.9 / 1.9 | 5.6 / 11.6 |
| CPU per request, µs | **32** | 235 | 84 | 146 |
| `add` with 64 KB of arguments, 32 connections, requests/s | 20,232 | 1,552 | **21,376** | 3,040 |
| `wait`, 500 at once, requests/s (5,000 is perfect) | 4,814 | **5,000** | 4,744 | 4,894 |
| `wait`, 2,000 at once, requests/s (20,000 is perfect) | 17,213 | **19,598** | 19,244 | 9,346, and 472 failed connections |
| p50 / p99, ms | 121 / 126 | 101 / 114 | 101 / **104** | 134 / 167 |
| 5,000 idle connections and 32 busy, requests/s | **140,304** | 33,780 | 73,954 | 10,197 |
| p99, ms | 1.9 | 4.5 | **0.8** | 7.2 |
| Memory at start / busy / with 5,000 idle, MB | 3 / 7 / **125** | 13 / 31 / 220 | 3 / 11 / 234 | 86 / 358 / 695 |

Two more tools show what waiting costs in Blood:

| 100 ms of waiting | 500 at once | 2,000 at once |
|---|---|---|
| `block`: sleeps in the handler, holding a thread | 2,040/s | not measured |
| `wait`: returns `.Wait` with a sleep | 4,814/s | 17,213/s |
| `fetch`: returns `.Wait` with a request to a slow service | 4,762/s | 15,112/s |

## Reading it

- Blood has no async, so a handler that blocks holds a thread, and a process has about 210 for them. `.Wait` hands the waiting to the SDK. Any Blood tool that calls something slow should use it.
- The 64 KB row for Go, Rust and TypeScript is from an earlier run on the same day.
- This compares SDKs, not languages. They do different amounts of work per request, and each could be made faster.
- The load generator shares the machine, so the highest rates are lower than the server could reach alone. CPU per request does not have that problem.
- TypeScript runs on one core here. Several processes would multiply its throughput, but not lower its CPU per request.
- One run each, on a laptop. Differences under about 20% mean nothing.
- Real tools spend their time on databases and networks. There the SDK rarely matters.
