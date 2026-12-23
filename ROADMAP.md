# Roadmap

The goal is to meet the [Tier 1 SDK requirements](https://modelcontextprotocol.io/community/sdk-tiers).

| Requirement | State |
|---|---|
| Server conformance, 2026-07-28 | Done: all 37 required scenarios |
| Tasks extension, server | Done: all 10 scenarios (not required for any tier) |
| Events extension, server | Done against the proposed scenarios. The extension is in beta |
| Client conformance, 2026-07-28 | Done: all 32 required scenarios, and the 6 optional sign-in ones |
| Sign-in extensions, client | Done: client credentials, enterprise-managed authorization, workload identity and DPoP, all 6 scenarios (not required for any tier) |
| Documentation with examples for all features | Done |
| Versioning, dependency policy and roadmap | Done |
| Stable release | Blocked: Blood is pre-alpha |
| Issue triage and fix times | Starts when the repository is public |

## Next

1. A schema derived from a Blood struct, so tools need not write JSON Schema by hand.
2. Tasks, events and webhooks that survive a restart.

## Not planned

- Protocol revisions before 2026-07-28.
