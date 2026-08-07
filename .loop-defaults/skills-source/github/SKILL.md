---
name: github
description: PR and issue workflows
when_to_use: pr-babysitter patterns
required_tools: [shell]
allowed_commands: [gh, git]
forbidden_actions: [force push main, merge without approval]
inputs: [pr_url]
outputs: [status_notes]
verification: [ci status]
---
# GitHub Skill
Require approval before merge or protected-branch push.
