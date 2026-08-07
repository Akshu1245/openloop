---
name: coding
description: Implement bounded coding tasks with minimal scope
when_to_use: Implementation and repair phases
required_tools: [file_read, file_write, shell]
allowed_commands: [pytest, ruff, npm test, git status, git diff]
forbidden_actions: [weaken tests, access secrets, push to main]
inputs: [bounded_task, allowed_files]
outputs: [diff, command_evidence]
verification: [unit tests, lint, typecheck]
---
# Coding Skill
Prefer smallest diff. Follow project conventions. Never weaken tests.
