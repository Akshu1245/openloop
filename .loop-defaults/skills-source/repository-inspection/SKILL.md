---
name: repository-inspection
description: Read-only repository discovery
when_to_use: Intake and planning
required_tools: [file_list, file_read]
allowed_commands: [git status, git log]
forbidden_actions: [writes in L1]
inputs: [repo_root]
outputs: [stack_report]
verification: [report exists]
---
# Repository Inspection
Prefer read-only discovery. Summarize stack and risks.
