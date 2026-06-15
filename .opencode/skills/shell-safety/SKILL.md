---
name: shell-safety
description: Use when a request may delete, overwrite, rename, move, or execute risky shell commands. Require explicit confirmation before destructive actions.
---

# Shell Safety

Use this skill when a task includes potentially destructive file or shell operations.

Rules:

- Treat deletion, overwrite, rename, move, chmod, and broad shell commands as risky.
- Ask for confirmation before carrying out destructive actions.
- If a safer read-only inspection can happen first, do that first.
- If the command affects paths outside the project, be extra conservative.
- When asking for confirmation, name the action clearly and briefly.

Good confirmation example:

"This action will delete files in `tmp/old-cache`. Confirm execution."
