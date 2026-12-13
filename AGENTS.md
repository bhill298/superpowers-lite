# Repository Guidelines

## Project Structure & Module Organization

This repository contains a Python 3.11+ installer for manually invoked Superpowers workflows in Codex, OpenCode v2, Claude Code, Pi, and Antigravity CLI.

- `superpowers-lite.py`: the standalone installer, harness adapters, smoke tests, upstream pinning, ownership tracking and recovery. New installs keep guidance inside entries. Only migration from Lite 2 restores previously managed settings and instructions.
- `README.md`: installation, migration, configuration, and verification documentation.
- `LICENSE`: project licensing.

`tests/` contains the portable regression suite and optional native integration scripts. Supporting workflow assets come from upstream. Use the hyphenated script filename, `superpowers-lite.py`. Generated caches and local integration fixtures are ignored by Git.

## Build, Test, and Development Commands

Run commands from the repository root. No dependency installation or build step is required; substitute `python3` on Linux when needed.

- `python superpowers-lite.py --help`: inspect supported options.
- `python -m py_compile superpowers-lite.py`: check syntax; creates `__pycache__/`.
- `python superpowers-lite.py --home <temporary-directory> --only codex --dry-run`: validate an isolated installation plan without changing installation targets.
- `python superpowers-lite.py --smoke-test latest`: test the latest release in a temporary home. Use `--smoke-test --source <local-upstream-checkout>` for a local source.

## Coding Style & Naming Conventions

Match existing Python style: four-space indentation, snake_case functions and variables, PascalCase classes, UPPER_SNAKE_CASE constants, and predominantly single-quoted strings. Use `pathlib.Path` for paths and `SetupError` for actionable validation failures. Keep the installer standard-library-only. No formatter or linter configuration is checked in.

Generated entry names must be lowercase kebab-case, 1–64 characters, with the default `superpowers-` prefix.

## Testing Guidelines

Run `python -m unittest discover -s tests -v` for the portable suite. Optional native integration fixtures are not checked in. See tests/README.md for their requirements. No coverage threshold is configured. Use standard-library `unittest` and `tests/test_*.py` names. Load the standalone script through `tests/lite_test_support.py`.

Exercise install/update/uninstall, modified-file protection, configuration round trips, rollback, and recovery using temporary homes. Verify Windows and Linux path behavior when changing filesystem operations. Report checks actually run and any unavailable fixtures.

## Commit & Pull Request Guidelines

History contains only short descriptive subjects (`Initial commit`, `Create LICENSE`); no formal prefix convention is established. Use concise, imperative subjects.

PR descriptions should explain the behavior change, affected harnesses, validation commands/results, and configuration or migration implications. Link related issues when applicable. Preserve ownership checks, backup handling, and user edits; never test installation against real user configuration.
