# Policies

## Versions

The SDK follows [Semantic Versioning](https://semver.org). Before 1.0, a minor version may break callers and a patch version does not. From 1.0, only major versions break callers.

Breaking means that code using public names, or a client talking to a server built with the SDK, has to change. Raising the required Blood version counts. Every breaking change is in the [changelog](../CHANGELOG.md) with what to do about it.

1.0 will wait for a Blood release that its authors consider ready for production.

## Protocol revisions

Each SDK version says which protocol revisions it supports. Features the protocol deprecates are marked in the SDK's documentation in the same release, and stay until the protocol removes them.

## Dependencies

The SDK depends on Blood's own `http`, `tls`, `jwt`, `ratelimit`, `regex` and `yaml` packages, and nothing else. The optional `durable` package adds Blood’s `kv` for locking, checksummed recovery and atomic batches. `package.lock` pins their exact contents.

- Blood is pinned to one version. Each new Blood release is tried within two weeks, and adopted once every test passes.
- A security fix in Blood is adopted as soon as every test passes, in a patch release.
- The conformance suite is pinned in `scripts/conformance.sh`, and updated in its own change.
- The edition for stdio depends only on `ratelimit`, `regex` and `yaml`, which get no permissions.
- A new dependency needs a reason that a small amount of code could not answer.
