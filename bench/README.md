# Benchmark

The same small server on four SDKs: `add` answers at once, and `wait` sleeps for 100 ms first. Each uses its SDK's own way of serving stateless HTTP with JSON answers. `just bench` builds and runs everything. You need Go, Rust and Node.js.

Measured on 2026-12-24 on a Linux VM with 8 cores of an AMD EPYC 9554P and 16 GB, Ubuntu 24.04, nothing else running. The server had cores 0 to 3, and the load generator cores 4 to 7: `ulimit -n 65536; BENCH_SERVER_CPUS=0-3 BENCH_LOAD_CPUS=4-7 just bench`. SDK v0.4.0 on Blood 0.0.21, Go SDK 1.9.1 (Go 1.27.3), rmcp 3.17.0 (Rust 1.99.1), TypeScript SDK 2.6.0 (Node 24.22.2). Each number is the median of five runs, whose raw output is in [results](results).

| | Blood | Go | Rust | TypeScript |
|---|---|---|---|---|
| `add`, 1 connection, requests/s | **24,018** | 3,963 | 10,879 | 2,167 |
| `add`, 64 connections, requests/s | **155,573** | 12,991 | 57,645 | 2,720 |
| p50 / p99, ms | **0.3 / 2.2** | 2.7 / 24.3 | 1.0 / 3.3 | 20.1 / 56.1 |
| CPU per request, µs | **24** | 253 | 64 | 498 |
| `add` with 64 KB of arguments, 32 connections, requests/s | **12,418** | 667 | **12,320** | 1,489 |
| `wait`, 500 at once, requests/s (5,000 is perfect) | 4,802 | 4,882 | **4,936** | 3,121 |
| `wait`, 2,000 at once, requests/s (20,000 is perfect) | 16,903 | 13,051 | **19,618** | 2,713 |
| p50 / p99, ms | 119 / 148 | 144 / 289 | **102 / 106** | 361 / 759 |
| 5,000 idle connections and 32 busy, requests/s | **139,487** | 15,920 | 58,390 | 2,569 |
| p99, ms | **1.9** | 7.7 | **1.9** | 39.1 |
| Memory at start / busy / with 5,000 idle, MB | 5 / **10** / 52 | 10 / 18 / **31** | **4** / 13 / 175 | 90 / 353 / 511 |

Two more tools show what waiting costs in Blood:

| 100 ms of waiting | 500 at once | 2,000 at once |
|---|---|---|
| `block`: sleeps in the handler, holding a thread | 2,090/s | not measured |
| `wait`: returns `.Wait` with a sleep | 4,802/s | 16,903/s |
| `fetch`: returns `.Wait` with a request to a slow service | 4,871/s | 17,525/s |

## Reading it

- Blood has no async, so a handler that blocks holds a thread, and a process has about 210 for them: 210 threads that each wait 100 ms make the 2,090 calls a second of `block`. `.Wait` hands the waiting to the SDK. Any Blood tool that calls something slow should use it.
- This compares SDKs, not languages. They do different amounts of work per request, and each could be made faster.
- Go and Rust used all four of the server's cores. TypeScript runs on one. Several processes would multiply its throughput, but not lower its CPU per request.
- Rows varied between runs by up to about ±30% around the median, and Go most. The p99 latencies varied much more, so read them as rough. Differences under about 30% mean nothing: Blood and Rust are even with 64 KB of arguments.
- Without `BENCH_SERVER_CPUS` and `BENCH_LOAD_CPUS`, or on macOS, the load generator shares the server's cores. The highest rates are then lower than the server could reach alone. CPU per request does not have that problem.
- An earlier version of this page measured v0.1.0 on an Apple M2. A different machine gives different numbers, so do not compare the two.
- Real tools spend their time on databases and networks. There the SDK rarely matters.
