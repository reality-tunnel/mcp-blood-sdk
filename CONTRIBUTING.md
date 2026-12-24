# Contributing

You need Blood 0.0.21, `just`, `jq`, Node.js, Bun and Python 3.

```sh
just test    # everything CI runs
just unit    # the fast part
just tear    # random orders of overlapping actions, with https://github.com/anomalyco/tear
```

| Path | What it is |
|---|---|
| `mcp/` | The SDK |
| `conformance/` | The server and client that the official suites and our own tests run |
| `scripts/` | Runs the suites, and tests the real programs end to end |
| `tests/` | Races, random input and hostile callers |
| `examples/` | Programs that the docs refer to |
| `bench/` | The comparison with the official SDKs |

[How the SDK is built](docs/architecture.md) explains the parts of `mcp/`, the threads, the tests, and the rules that are easy to break.
Code follows the [style guide of Blood](https://github.com/anomalyco/blood/blob/HEAD/docs/blood-style.md): one idea per file, types that rule out nonsense, and comments that say why. `just lint` must have no warnings.

A behavior change needs a test. If the specification requires the behavior, the pull request should quote the sentence.

## Issues

Each issue gets one type (`bug`, `enhancement`, `question`), one status (`needs confirmation`, `needs repro`, `ready for work`, `good first issue`, `help wanted`), and, once it is actionable, a priority from `P0` to `P3`. `P0` means a severe vulnerability, or that connecting, exchanging messages, tools, resources or prompts do not work at all.
