# Superpowers Lite

Install selected [Superpowers](https://github.com/obra/superpowers) workflows and invoke them by name. The agent can read the rest of the library as needed. Lite leaves your global instructions alone.

## Install

Download [superpowers-lite.py](superpowers-lite.py) and run it with Python 3.11 or newer.

```sh
python superpowers-lite.py --dry-run
python superpowers-lite.py
```

The installer looks for supported agents on PATH and in your home directory. To choose which ones get the skills, pass `--only codex,opencode`. Restart those sessions after installation.

| Agent | Start brainstorming | Default location |
|---|---|---|
| Codex | `$superpowers-brainstorming` | `~/.codex/skills` |
| OpenCode v2 (2.0.4 or later) | `@superpowers-brainstorming` | `~/.config/opencode/skills` |
| Claude Code | `/superpowers-brainstorming` | `~/.claude/commands` |
| Pi | `/skill:superpowers-brainstorming` | `~/.pi/agent/skills` |
| Antigravity CLI | `/superpowers-brainstorming` | `~/.gemini/config/skills` |

Use the same syntax for `superpowers-writing-plans` and `superpowers-subagent-driven-development`. Follow the name with your task. In OpenCode, select the skill from the `@` suggestions or the `/skills` menu. Claude Code needs normal mode. In `--bare` mode it can send the slash command as plain text.

Supporting skills live in `~/.local/share/superpowers-lite/bundles`. The agent sees only your chosen entry points in its skills menu.

## Update and test

To update installed workflows to the latest release and check the installed files, run

```sh
python superpowers-lite.py --update
python superpowers-lite.py --smoke-test
```

This preserves each agent's skill selection and prefix. A fresh install still uses the revision pinned in the script.

### Change the default for future installs

To pin the version you already have, run

```sh
python superpowers-lite.py --update-pin installed
```

If your agents use different versions, add `--only codex` or another agent name. The installer compares the local files with the upstream commit before changing `DEFAULT_REF`.

To preview a new release, run `python superpowers-lite.py --smoke-test latest`. It tests installation and removal in a temporary home and prints the command to pin that exact commit. Once pinned, use `python superpowers-lite.py --update --ref pinned` to update existing installs.

`--update-pin` only advances to a newer commit in the same history. Add `--dry-run` to preview the change.

## Customize

```sh
python superpowers-lite.py --only codex --skills brainstorming,executing-plans,systematic-debugging
python superpowers-lite.py --only opencode --name-prefix sp-
```

| Option | Use |
|---|---|
| `--only` | Comma-separated list of `codex,opencode,claude,pi,antigravity`. |
| `--skills` | Replace the selected agents' public entries. Supporting skills remain available privately. |
| `--name-prefix` | Defaults to `superpowers-`. Final names must be 1–64 lowercase letters, digits or single separating hyphens. |
| `--ref` | Choose a release tag, branch, commit, `latest` or `pinned` for one install or update. |
| `--source` | Use a local upstream checkout, including local edits, instead of downloading. |
| `--home` | Use a separate home for testing. Ignores inherited agent paths and project configuration. |
| `--audit` | Look for existing Superpowers plugins, hooks and startup instructions. Run `--dry-run` separately to check entry names. |
| `--opencode-config` | Include an additional OpenCode config file in conflict checks. |

Lite respects `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG`, `XDG_CONFIG_HOME` and `XDG_DATA_HOME`. Keep these paths consistent across runs. Custom plugins and nonstandard discovery paths can still introduce conflicts.

Shell workflows need Bash, Git and Unix utilities. On Windows use Git Bash or WSL. The optional visual companion needs Node and the graph renderer also needs Graphviz. Delegated workflows require a harness or extension that supports subagents. Lite leaves model selection, reasoning effort and permissions to the harness.

## Uninstall and recovery

Remove the Codex entries only with

```sh
python superpowers-lite.py --uninstall --only codex
```

**Omitting `--only` removes Lite from every installed agent.** Add `--prune` to remove unused libraries after closing any sessions still using them. Back up any entries you edited and restore the originals before removing them.

If an installation was interrupted, make sure no installer is running, then use `python superpowers-lite.py --recover`. Keep `~/.local/share/superpowers-lite/transactions` private. It can contain backups of your configuration.

See [testing](tests/README.md) for the offline regression suite, native integration checks and upstream helper tests.
