---
name: testing
description: Add and run tests without gaming assertions
when_to_use: When verification fails or coverage is required
required_tools: [shell, file_write]
allowed_commands: [pytest, npm test]
forbidden_actions: [skip tests, delete tests, assert True hacks]
inputs: [failure_output]
outputs: [tests]
verification: [tests pass]
---
# Testing Skill
Write real assertions. Do not skip or delete failing tests to go green.
