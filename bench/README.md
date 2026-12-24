# Benchmark

The same small server on four SDKs: `add` answers at once, and `wait` sleeps for 100 ms first. Each uses its SDK's own way of serving stateless HTTP with JSON answers. `just bench` builds and runs everything. You need Go, Rust and Node.js.

Measured on 2026-12-23 on an Apple M2 with 8 cores, macOS 26.6, plugged in, with other programs open. Blood 0.0.19, Go SDK 1.9.1 (Go 1.27.3), rmcp 3.17.0 (Rust 1.99.1), TypeScript SDK 2.6.0 (Node 24.22.2).

| | Blood | Go | Rust | TypeScript |
|---|---|---|---|---|
| `add`, 1 connection, requests/s | **30,731** | 9,427 | 16,262 | 7,438 |
| `add`, 64 connections, requests/s | **136,935** | 22,181 | 71,040 | 9,688 |
| p50 / p99, ms | 0.4 / **1.6** | 0.9 / 16.3 | 0.9 / 1.9 | 5.7 / 12.5 |
| CPU per request, µs | **26** | 237 | 85 | 149 |
| `add` with 64 KB of arguments, 32 connections, requests/s | 17,467 | 1,514 | **20,342** | 3,156 |
| `wait`, 500 at once, requests/s (5,000 is perfect) | 4,959 | **5,000** | 4,982 | 4,910 |
| `wait`, 2,000 at once, requests/s (20,000 is perfect) | 19,477 | **19,577** | 19,485 | 9,043, and 545 failed connections |
| p50 / p99, ms | 102 / 116 | 100 / 114 | 102 / **104** | 132 / 165 |
| 5,000 idle connections and 32 busy, requests/s | **143,619** | 32,774 | 69,958 | 10,274 |
| p99, ms | 1.8 | 4.7 | **0.9** | 7.4 |
| Memory at start / busy / with 5,000 idle, MB | 4 / 6 / **44** | 13 / 31 / 217 | 3 / 11 / 248 | 87 / 359 / 659 |

Two more tools show what waiting costs in Blood:

| 100 ms of waiting | 500 at once | 2,000 at once |
|---|---|---|
| `block`: sleeps in the handler, holding a thread | 2,002/s | not measured |
| `wait`: returns `.Wait` with a sleep | 4,959/s | 19,477/s |
| `fetch`: returns `.Wait` with a request to a slow service | 4,414/s | 13,457/s |

## Reading it

- Blood has no async, so a handler that blocks holds a thread, and a process has about 210 for them. `.Wait` hands the waiting to the SDK. Any Blood tool that calls something slow should use it.
- `just bench` leaves out the 64 KB row. It was measured later the same day, on battery, and is the mean of two runs of `build/bench/load -c 32 -pad 65536`.
- This compares SDKs, not languages. They do different amounts of work per request, and each could be made faster.
- The load generator shares the machine, so the highest rates are lower than the server could reach alone. CPU per request does not have that problem.
- TypeScript runs on one core here. Several processes would multiply its throughput, but not lower its CPU per request.
- One run each, on a laptop, except where it says otherwise. Differences under about 20% mean nothing.
- Real tools spend their time on databases and networks. There the SDK rarely matters.
