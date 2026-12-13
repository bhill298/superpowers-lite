# Superpowers Lite 3.0

Start a [Superpowers](https://github.com/obra/superpowers) workflow by name. Once you've started it, the agent can read the other skills it needs to finish the task. Lite installs no startup hook. The workflow reminders live inside the entries you invoke.

## Install

Download [superpowers-lite.py](superpowers-lite.py) and run it with Python 3.11 or newer. Use `python3` on Linux if needed.

```sh
python superpowers-lite.py
```

Lite installs the pinned revision for the harnesses it finds on PATH or in your home directory. Restart those sessions after installation. To preview the changes, add `--dry-run`. To choose the harnesses yourself, use `--only codex,opencode`.

| Harness | Start brainstorming | Default location |
|---|---|---|
| Codex | `$superpowers-brainstorming` | `~/.codex/skills` |
| OpenCode v2 | `@superpowers-brainstorming` | `~/.config/opencode/skills` |
| Claude Code | `/superpowers-brainstorming` | `~/.claude/commands` |
| Pi | `/skill:superpowers-brainstorming` | `~/.pi/agent/skills` |
| Antigravity CLI | `/superpowers-brainstorming` | `~/.gemini/config/skills` |

Use the same syntax for `superpowers-writing-plans` and `superpowers-subagent-driven-development`. Follow the name with your task. In OpenCode, select the skill from the `@` suggestions or the `/skills` menu. Claude Code needs normal mode. In `--bare` mode it can send the slash command as plain text.

The full supporting library stays outside skill discovery under `~/.local/share/superpowers-lite/bundles`. Lite omits the two bootstrap skills and keeps the upstream helpers, templates and platform references. Only the selected entry points appear in your harness. Manual invocation controls discovery. It doesn't prevent an agent from reading files.

## Update and test

```sh
python superpowers-lite.py --update
python superpowers-lite.py --smoke-test
```

`--update` follows the latest published Superpowers release. It updates only the harnesses you've installed and keeps each one's skills and prefix. A plain install uses the exact commit in `DEFAULT_REF`. Updating an installation and changing that default are separate operations.

**To test a release before installing it**, run the first command below. It prints the exact pin command for the tested commit. Use that command in place of the second line if you want to guard against a newer release appearing between steps.

```sh
python superpowers-lite.py --smoke-test latest
python superpowers-lite.py --update-pin latest
python superpowers-lite.py --update --ref pinned
```

**To pin what you already installed**, use this order.

```sh
python superpowers-lite.py --update
python superpowers-lite.py --smoke-test installed
python superpowers-lite.py --update-pin installed
```

- `--smoke-test` defaults to `installed`. It checks the actual entries, library hashes, skill and tool paths, and manual invocation settings offline. Use `--only opencode` to check one harness.
- `--smoke-test latest` downloads the release and exercises a default install, all available skills, a repeat install, uninstall and pruning in a temporary home across all five harnesses. You can substitute `pinned`, `HEAD` for upstream's default branch, a tag or a commit. Use `--smoke-test --source /path/to/superpowers` for a local checkout.
- `--update-pin` tests a new revision before replacing the commit in this copy of the script. It accepts the same remote targets and `installed`. It only advances to a newer commit on the same upstream history. Add `--dry-run` to preview. Pinning from an installation verifies the files against an upstream download. If your harnesses use different revisions, select one with `--only`.
- The installer checks for missing workflow files, empty skills, unsupported frontmatter and the Node metadata the visual helpers need. The built-in smoke tests don't execute downloaded helpers, start harnesses or call models. They can't predict whether a model will follow every step of a long workflow.

## Customize

```sh
python superpowers-lite.py --only codex --skills brainstorming,executing-plans,systematic-debugging
python superpowers-lite.py --only opencode --name-prefix sp-
```

| Option | Use |
|---|---|
| `--only` | Comma-separated list of `codex,opencode,claude,pi,antigravity`. |
| `--skills` | Replace the selected harnesses' public entries. Supporting skills remain available privately. |
| `--name-prefix` | Defaults to `superpowers-`. Final names must be 1–64 lowercase letters, digits or single separating hyphens. |
| `--ref` | Choose a release tag, branch, commit, `latest` or `pinned` for one install or update. |
| `--source` | Use a local upstream checkout, including local edits, instead of downloading. |
| `--home` | Use a separate home for testing. Ignores inherited harness paths and project configuration. |
| `--audit` | Report known full Superpowers plugins, hooks and startup instructions. Use `--dry-run` to check the selected entry names too. |
| `--opencode-config` | Include an additional OpenCode config file in conflict checks. |

Lite respects `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG`, `XDG_CONFIG_HOME` and `XDG_DATA_HOME`. Keep these paths consistent across runs. Custom plugins and nonstandard discovery paths can still introduce conflicts.

Shell workflows need Bash, Git and Unix utilities. On Windows use Git Bash or WSL. The optional visual companion needs Node and the graph renderer also needs Graphviz. Delegated workflows require a harness or extension that supports subagents. Lite leaves model selection, reasoning effort and permissions to the harness.

## Upgrading from Lite 2

Run `python superpowers-lite.py --update --dry-run` to preview, then `python superpowers-lite.py --update`. Upgrade OpenCode to v2.0.4 or later first. To remove an old installation instead, use `--uninstall`.

On the first upgrade or removal, Lite uses its ownership manifest to remove its previous global reminder blocks and restore unchanged settings, including old OpenCode permissions and optional Codex preferences. It preserves later user edits. Rewriting a settings file during migration can remove comments and formatting. The transaction backup keeps the original. New installs leave global settings and instruction files alone.

If you used the original shared `.agents/skills` layout, remove it with its original installer first. Lite 3 won't delete unowned skills or shell settings.

## Uninstall and recovery

```sh
python superpowers-lite.py --uninstall --only codex
python superpowers-lite.py --uninstall --prune
```

Without `--only`, uninstall removes every remaining Lite installation. Close old sessions before using `--prune` to remove unused libraries. You can also prune after uninstalling the last harness. If you edited an owned entry, save your edits and restore the original before replacing or removing it.

Lite checks ownership before writing and rolls back failed installs. After an interruption, make sure no installer is running, then use `python superpowers-lite.py --recover`. Backups and journals stay in `~/.local/share/superpowers-lite/transactions` and can contain private configuration.

See [testing](tests/README.md) for the offline regression suite, native integration checks and upstream helper tests.
