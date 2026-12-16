# 把下面这段放进项目根目录的 AGENTS.md / CLAUDE.md

## Long-term memory (agent-memory-kit)

- Before starting a task, load relevant project memory:
  `python /absolute/path/to/memory_kit.py context "<task keywords>" -n 8`
- When the user confirms a convention, fixes a non-obvious bug, or states a
  preference, store it:
  `python /absolute/path/to/memory_kit.py add "<concise fact>" -t <tags>`
- Prefer `--scope project` for repo-specific facts and `--scope global` for
  user-wide preferences.
- Never store secrets, tokens, passwords, or personal data in memory.