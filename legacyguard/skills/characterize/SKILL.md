---
name: characterize
description: Developer writes characterization tests (current behaviour, not correct behaviour) for a file or one function under tests/legacyguard/.
argument-hint: <file[::qualname]> [force]
arguments: target force
disable-model-invocation: true
allowed-tools: Bash(python3 *lg.py*)
---

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lg.py" --skill characterize "$target" "$force" 2>&1`

Show the output above to the developer as it is.
