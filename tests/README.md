# Testing Lite

Run from the repository root with Python 3.11 or newer. The portable tests create their own fixtures and temporary homes. They don't require a network connection or installed harnesses.

```sh
python -m py_compile superpowers-lite.py
python -m unittest discover -s tests -v
```

Run on Linux or WSL to include symlink cases that Windows may skip. Use `python superpowers-lite.py --smoke-test latest` to exercise all adapters with a real release in a temporary home.

## Native checks

Use a checkout of the desired Superpowers revision at `.superpowers-review/upstream`. These checks exercise real CLI or SDK discovery and invocation with local mock providers or an in-memory transport. They check that ordinary prompts omit Lite and explicitly invoked workflows receive the entry and its guidance. They don't evaluate model performance.

```sh
# Codex and Claude Code, for the CLIs found on this machine
python tests/native_harness_checks.py

# OpenCode v2, using the native executable so the server exits with the test
python tests/v2_native_check.py --binary /path/to/opencode

# Pi, with Node and an installed Pi coding agent package
python tests/native_pi_checks.py --source .superpowers-review/upstream --pi-package /path/to/pi-coding-agent

# Antigravity CLI, with agy on PATH
python tests/native_antigravity_checks.py --source .superpowers-review/upstream
```

## Upstream helpers

These commands download the pinned revision and execute its plan helpers in a disposable Git repository. They verify task isolation, review diffs and how a failed test affects the progress ledger.

```sh
# Linux or WSL
python3 tests/upstream_linux_check.py

# Windows with Git Bash
python tests/upstream_linux_check.py --git-bash "C:/Program Files/Git/bin/bash.exe"
```

With Node and Graphviz on PATH, add `--visuals` to render diagrams and serve a test screen on localhost. The test doesn't open a browser.
