# Roadmap

The goal is to meet the [Tier 1 SDK requirements](https://modelcontextprotocol.io/community/sdk-tiers).

| Requirement | State |
|---|---|
| Server conformance, 2026-07-28 | Done: all 37 required scenarios |
| Tasks extension, server | Done: all 10 scenarios (not required for any tier) |
| Events extension, server | Done against the proposed scenarios. The extension is in beta |
| Skills extension, server and client | Done: all 7 scenarios. The extension is in beta (not required for any tier) |
| MCP Apps extension, server | Done, for the stable specification of 2026-01-26. The conformance suite has no scenarios for it (not required for any tier) |
| MCP Apps extension, client | Fetches pages and says what to allow them. Showing them is left to the program |
| Client conformance, 2026-07-28 | Done: all 32 required scenarios, and the 6 optional sign-in ones |
| Sign-in extensions, client | Done: client credentials, enterprise-managed authorization, workload identity and DPoP, all 6 scenarios (not required for any tier) |
| Documentation with examples for all features | Done |
| Versioning, dependency policy and roadmap | Done |
| Stable release | Blocked: Blood is pre-alpha |
| Issue triage and fix times | Starts when the repository is public |

## In the checkout since v0.3.0

- [Derived tools and schemas](docs/guide.md#tools) cover typed arguments, results and forms. The handwritten handler API remains available.
- The [stdio edition](docs/guide.md#without-the-network) builds with four permissions. Its release tag is still pending.
- [Other HTTP paths](docs/guide.md#other-http-paths) share the MCP listener and admission checks. A bound server can report its port before it handles signals.
- The optional [durable package](docs/guide.md#durable-storage) recovers tasks, events and webhook subscriptions after a single process restarts. Power loss and multiple writers remain outside its guarantees.
- [Typed clients](docs/guide.md#client) report incomplete results and unknown content blocks. See the [upgrade notes](CHANGELOG.md#unreleased).

## Not planned

- Protocol revisions before 2026-07-28.
