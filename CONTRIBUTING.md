# Contributing

You need Blood 0.0.19, `just`, `jq`, Node.js, Bun and Python 3.

```sh
just test    # everything CI runs
just unit    # the fast part
just tear    # random orders of overlapping actions, with https://github.com/anomalyco/tear
```

| Path | What it is |
|---|---|
| `mcp/` | The SDK. `dispatch.blood` answers a request, `http.blood` and `stdio.blood` carry it. |
| `conformance/server/` | The server the official suite tests |
| `scripts/events.sh` | Runs the Events scenarios, which are not in a released suite yet |
| `scripts/e2e.py` | Transport behavior the suite does not test |
| `examples/` | Servers that the docs refer to |

A behavior change needs a test. If the specification requires the behavior, the pull request should quote the sentence.

## Issues

Each issue gets one type (`bug`, `enhancement`, `question`), one status (`needs confirmation`, `needs repro`, `ready for work`, `good first issue`, `help wanted`), and, once it is actionable, a priority from `P0` to `P3`. `P0` means a severe vulnerability, or that connecting, exchanging messages, tools, resources or prompts do not work at all.
