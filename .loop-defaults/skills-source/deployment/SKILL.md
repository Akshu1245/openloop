---
name: deployment
description: Deployment changes with HITL
when_to_use: Deploy-related goals
required_tools: [shell]
allowed_commands: [docker build]
forbidden_actions: [prod deploy without approval]
inputs: [target_env]
outputs: [plan]
verification: [human approval]
---
# Deployment Skill
Never deploy to production without an approval gate.
