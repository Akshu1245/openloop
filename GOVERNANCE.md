# Governance

OpenLoop is maintainer-led while the project is young. The goal is to make contribution and
technical authority explicit rather than pretending an early project already has a foundation.

## Decision rules

- Bug fixes and focused adapters should arrive as small pull requests with tests.
- Changes to verification, security, promotion gates, archive safety or destructive operations
  require tests that demonstrate the unsafe/failing case before the fix.
- A new runtime must degrade honestly when its capability cannot be detected.
- A new network dependency must explain why the host-native path cannot satisfy the need.
- No model, vendor or agent framework becomes mandatory for the core loop.

## Evolution changes

The evolution plane may propose project context and skills. It does not have governance
authority. Changes to core prompts, verification policy, routing policy or this governance file
go through ordinary source review.

## Maintainers

Maintainers are the people with merge/release access in the GitHub repository. The repository
history is the source of truth; this file deliberately does not invent titles or affiliations.
