# Superpowers Lite 2.3.5

Superpowers Lite installs manual commands for Codex, OpenCode, Claude Code, Pi and Antigravity CLI. You start a workflow by name. The agent can then load the other Superpowers skills that workflow calls for. Lite adds a short reminder to your global instructions by default. It doesn't install a startup hook.

## Install

Requires Python 3.11 or newer. On Windows use `python`; on Linux substitute `python3` if needed.

```powershell
python .\superpowers-lite.py --only codex,opencode,claude,pi,antigravity --dry-run
python .\superpowers-lite.py --only codex,opencode,claude,pi,antigravity
```

Omitting `--only` selects harnesses found on PATH or with an existing configuration directory. Explicit `--only` also works before the harness is installed.

Lite runs `opencode --version` in a temporary profile so version detection leaves your OpenCode profile untouched. It supports v1 starting at 1.18.30 and v2 starting at 2.0.4. If detection is unavailable, use `--opencode-version 1` or `--opencode-version 2` for the current behavior of that major version. For older v2 installs, give the full version (for example, `--opencode-version 2.0.16`) so Lite knows whether to preserve Claude's instruction fallback.

Restart affected harness sessions after installation. Use one of these entries followed by your task.

| Harness | Brainstorming | Writing plans | Subagent development |
|---|---|---|---|
| Codex | `$superpowers-brainstorming` | `$superpowers-writing-plans` | `$superpowers-subagent-driven-development` |
| Claude Code, OpenCode v1, Antigravity | `/superpowers-brainstorming` | `/superpowers-writing-plans` | `/superpowers-subagent-driven-development` |
| OpenCode v2 | `@superpowers-brainstorming` | `@superpowers-writing-plans` | `@superpowers-subagent-driven-development` |
| Pi | `/skill:superpowers-brainstorming` | `/skill:superpowers-writing-plans` | `/skill:superpowers-subagent-driven-development` |

In [OpenCode v2](https://opencode.ai/docs/skills), type `@` and select the skill from the suggestions, or choose it from `/skills`. Earlier versions of Lite printed a slash command for v2. If you already installed the skills, you can use the correct mention without reinstalling.

Each entry tells the agent to read any required skills from the private library. Your invocation authorizes those reads for the requested workflow only.

To choose different public entry points:

```text
python superpowers-lite.py --only codex --skills brainstorming,executing-plans,systematic-debugging
```

This replaces only Codex's entry selection. Other harness installations retain their selections and libraries. A later update uses the default three entries unless you pass `--skills` again. An empty selection is an error; use `--uninstall` to remove entries. `--name-prefix` defaults to `superpowers-`; final names must be lowercase kebab case, 1–64 characters.

## Why the directories changed

The old shared `.agents/skills` installation plus Claude links exposed the same skills through multiple OpenCode discovery roots. [OpenCode issue #29950](https://github.com/anomalyco/opencode/issues/29950) reports unstable selection between such duplicates. Lite now creates distinct harness entry points:

| Harness | Entry location | Manual-entry control |
|---|---|---|
| Codex | `$CODEX_HOME/skills/<name>/SKILL.md`, default `~/.codex/skills` | Generated `agents/openai.yaml`: `policy.allow_implicit_invocation: false` |
| OpenCode v1 | `~/.config/opencode/skills/<name>/SKILL.md` | Exact `permission.skill.<name>: deny` rules hide model skill access; the native slash command expands the entry directly |
| OpenCode v2 | Same native OpenCode directory | `metadata.opencode/autoinvoke: false` |
| Claude Code | `~/.claude/commands/<name>.md` | `disable-model-invocation: true` on command-format skills |
| Pi | `$PI_CODING_AGENT_DIR/skills/<name>/SKILL.md`, default `~/.pi/agent/skills` | `disable-model-invocation: true` hides entries from automatic skill advertising; `/skill:<name>` expands them explicitly |
| Antigravity CLI | `~/.gemini/config/skills/<name>/SKILL.md` | Generated `disable-model-invocation: true`; explicit `/<name>` invocation |

Claude supports command files as skills. OpenCode does not discover that directory as a skill source, so installing all five harnesses creates no duplicate `.agents`/`.claude` skill trees. Lite does not disable discovery of unrelated Claude skills. Known same-name collisions in standard roots are rejected instead of silently overwritten.

For details, see [Codex skill policy](https://learn.chatgpt.com/docs/build-skills), [Claude command and skill compatibility](https://code.claude.com/docs/en/skills), [OpenCode v1 permissions](https://opencode.ai/v1/docs/permissions/) and [OpenCode v2 skill discovery](https://opencode.ai/docs/skills).

The full supporting skill library lives outside discovery roots, under `~/.local/share/superpowers-lite/bundles/<content-hash>`. Original upstream directory names, scripts, templates, and relative paths are preserved. Only selected entry points are public. This avoids unreliable dependency inference from prose mentions and avoids breaking shell scripts by renaming their sibling directories. The bootstrap skills `using-superpowers` and `diagnosing-superpowers` are omitted; required `using-superpowers/references` files remain at their original paths.

## Scoped workflow reminders

By default, Lite installs a short instruction block that applies only after you explicitly start a Lite workflow. It asks the agent to read complete skill instructions, track required stages and handoffs, load required finishing skills, and check verification/cleanup before claiming completion. It preserves user stopping points and approval gates. A matching task alone does not authorize starting a workflow, and subagents are told to complete their assigned task rather than restart the whole process.

In [Superpowers 7.1.0](https://github.com/obra/superpowers/releases/tag/v7.1.0), several steps in subagent-driven development live in separate reference files, including the branch check and final review. Lite tells the agent to read those when the workflow calls for them and use the workspace path the helper prints. Two plans named `plan.md` can have different workspaces in the same checkout.

To upgrade, rerun the installer with your desired harnesses and `--skills` selection, then restart those sessions. The three default entry names are unchanged. Lite upgrades older ownership manifests from schema 2 to 3. Use the current installer for later updates and uninstall.

| Harness | Global instruction file |
|---|---|
| Codex | `$CODEX_HOME/AGENTS.md`, or the existing nonempty `AGENTS.override.md` when that takes precedence |
| OpenCode | `$OPENCODE_CONFIG_DIR/AGENTS.md`, normally `~/.config/opencode/AGENTS.md` |
| Claude Code | `$CLAUDE_CONFIG_DIR/CLAUDE.md`, normally `~/.claude/CLAUDE.md` |
| Pi | First existing file in `$PI_CODING_AGENT_DIR` in the order `AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, `CLAUDE.MD`. Creates `AGENTS.md` if none exists. |
| Antigravity CLI | `~/.gemini/config/AGENTS.md` |

The block is enclosed by `<!-- superpowers-lite:workflow-<harness>:begin -->` and the matching `:end -->` marker. Ownership is recorded in the manifest. Updates replace only an unchanged owned block; uninstall removes it and removes an installer-created file only if nothing else remains. Existing user text, UTF-8 BOMs, and line endings outside the block are preserved. Edited, missing, malformed, duplicate, or unowned blocks stop replacement rather than silently overwriting instructions. Symlinks are retained and their resolved targets tracked; retargeting a managed file requires reconciliation. Project instruction files are not edited.

OpenCode v1 and [v2 starting at 2.3.1](https://github.com/anomalyco/opencode/pull/64474) read `~/.claude/CLAUDE.md` when there's no global `AGENTS.md`. When Lite creates `AGENTS.md`, it keeps those existing rules available by adding the Claude file to OpenCode's `instructions` list. Lite skips this step if the fallback is disabled, the file is empty or it contains only Lite's reminder. If you already listed the file as `~/.claude/CLAUDE.md` or by its absolute path, Lite keeps your entry. On Windows, it recognizes both slash styles. Uninstall removes only the path Lite added, even if you added or reordered other paths.

If you add an override file for Codex or Pi, rerun the installer to move the reminder. Pi uses an existing override even if it's empty. [Pi added overrides in 0.84.0](https://github.com/earendil-works/pi/releases/tag/v0.84.0). If you use an older Pi, keep the override out of its agent directory so Lite and Pi pick the same file.

Use `--no-workflow-guidance` to remove the reminder and keep the skills. Use `--workflow-guidance` to restore it.

```text
python superpowers-lite.py --only codex --no-workflow-guidance
python superpowers-lite.py --only codex --workflow-guidance
```

Lite remembers the reminder setting for each harness. Repeat your `--skills` selection when updating, then restart affected sessions. The reminder adds a little context to each session. How closely the agent follows it depends on the model.

If removing the reminder would delete OpenCode's `AGENTS.md`, OpenCode may start reading `~/.claude/CLAUDE.md` again. Lite stops before making changes if that file would automatically start Superpowers. Review the reported instructions before retrying.

See [Codex's global-file precedence](https://learn.chatgpt.com/docs/agent-configuration/agents-md), [OpenCode's instruction files](https://opencode.ai/docs/instructions) and [Claude's user instructions](https://code.claude.com/docs/en/memory).

## Source and configuration decisions

The script's `DEFAULT_REF` pins [Superpowers 7.1.0 at `522986d`](https://github.com/obra/superpowers/commit/522986dabe61efd8bee711a6ffe30df679cf6195). To use a different source for one run, pass `--ref` or `--source`.

```text
python superpowers-lite.py --ref <commit-or-tag> --dry-run
python superpowers-lite.py --source /path/to/local/superpowers --dry-run
```

Remote tags/branches resolve to an exact commit before downloading. The manifest records that commit, archive SHA-256, library content hash, and installer version. A local checkout records its path, Git HEAD when available, and actual installed content hash; local edits are included. An upstream behavioral frontmatter extension, such as hooks or special agent context, is rejected for review rather than silently discarded. Descriptive upstream headers stay in the private library as data; harness policy files are generated independently.

On Linux the library hash includes executable bits. A Windows checkout mounted in WSL can report every file as executable, so even identical file contents can give you a different hash. Use a clean checkout of the pinned commit on the Linux filesystem to compare it with the download.

To check the latest commit on upstream's default branch and update the script's pin in place:

```text
python superpowers-lite.py --update-default-ref --dry-run
python superpowers-lite.py --update-default-ref
```

This mode accepts only the optional `--dry-run` flag. If the pin is current, the check stops after downloading upstream HEAD. Otherwise Lite compares both revisions and tests all five harnesses with both OpenCode adapters in temporary homes. It upgrades the default entries to every available skill, repeats the update, uninstalls with `--prune` and tries a fresh default install. These checks don't run upstream helpers or native harnesses.

On success Lite atomically replaces only the `DEFAULT_REF` value, preserving the script's other bytes and permission bits. Run a normal installation afterward to update existing installations.

The compatibility check allows workflow prose changes, static diagrams, and new prose-only Markdown resources. The private library keeps just the version and module type from upstream's `package.json` for the visual companion and graph renderer. A version bump is fine. Removing the version, leaving it blank or changing the module type requires review.

The check rejects removed bundled files, unsupported skill metadata, changed or added helpers and other non-prose assets, changes to fenced code examples, and new unresolved local or `superpowers:` skill references. Existing unresolved references do not by themselves block an update.

Lite also checks the names and counts of template fields such as `[BRIEF_FILE]`, `{TASK}`, `{{TASK}}` and `${TASK}`. Changing a field in the instructions outside a prompt's code block can break a handoff. If a check fails, Lite reports the problem, exits with a nonzero status and leaves the pin unchanged. There's no override flag.

This is an installer-compatibility check, not a semantic audit of workflow prose or a guarantee of model behavior. Changed helper implementations require review even if their interfaces happen to remain compatible. Concurrent ref updaters are excluded by a sibling `.superpowers-lite-ref.lock`; after an interrupted updater, ensure it is no longer running before removing that stale lock and retrying.

Normal installation honors `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `PI_CODING_AGENT_DIR`, `OPENCODE_CONFIG_DIR`, `OPENCODE_CONFIG`, `XDG_CONFIG_HOME`, and `XDG_DATA_HOME`. If both OpenCode JSON and JSONC files exist, select the effective target with `--opencode-config`. Other config layers may still override it. Use the same environment/path settings for later updates and uninstall.

`--home <directory>` creates an isolated installation and ignores inherited harness path overrides. It is useful for testing or preparing a separate home; it does not reconfigure running CLIs to use that home. Explicit `--opencode-config` still applies. Lite refuses blank `--home` and `--only` values so an empty variable can't accidentally select your regular home or all installed harnesses.

Lite rewrites a JSONC or TOML file only when a setting needs to change. A rewrite loses comments and formatting. The transaction backup keeps the original file. If a JSON number would lose precision or fall outside the supported range, Lite stops before writing any changes.

Lite records each setting's previous value. Uninstall preserves later user edits. An update refuses to reapply an owned setting that you changed or deleted. Starting with 2.3.0, Lite records the resolved path for owned config settings. If you use a symlink, uninstall with the original target before repointing it.

Codex multi-agent and model preferences are **opt-in global settings**, not settings scoped to Superpowers:

```text
python superpowers-lite.py --only codex --enable-codex-multi-agent
python superpowers-lite.py --only codex --codex-subagent-effort high
python superpowers-lite.py --only codex --codex-subagent-model <supported-model>
```

Effort works independently of model. The multi-agent flag sets `agents.enabled` and only changes the older `features.multi_agent` switch if it's already configured. These preferences persist across Lite updates and restore previous values on uninstall when still unchanged. To relinquish owned tuning, uninstall Codex's Lite entries and reinstall without those flags. Model availability and spawn argument schemas depend on the harness.

## Pi and optional subagents

Install only the Pi adapter with `python superpowers-lite.py --only pi`, then restart Pi or run `/reload`. Invoke entries with `/skill:superpowers-brainstorming <task>` and the other names in the table above. On Pi 0.79.9 and 1.10.0, `enableSkillCommands: false` hides interactive command discovery but still permits a manually typed `/skill:<name>`. Lite leaves this preference and other Pi settings unchanged. Use Lite 2.2 or newer to manage Pi entries. If Lite placed the reminder in `AGENTS.override.md`, use 2.3.1 or newer for updates and uninstall.

Neither tested Pi version has a built-in subagent tool. An installed extension can supply one, such as Pi's [reference subagent extension](https://github.com/earendil-works/pi/tree/main/packages/coding-agent/examples/extensions/subagent). Lite leaves extensions, roles and model settings up to you. Check that your extension has the tools and roles the workflow needs.

Without a subagent tool, upstream's `executing-plans` allows an inline implementation and a separate self-review, which the agent should disclose. If you ask for an independent review or the workflow requires one, Lite tells the agent to stop and explain what's missing.

For extensions without resume support, the guidance permits a fresh isolated worker with the previous report and remaining findings. That loses the original worker's private context. Explicit model constraints must be preserved; an unsupported override is not permission to switch models. These instructions need model compliance and do not guarantee that every third-party extension can execute every upstream workflow.

Pi also discovers shared `.agents/skills`, project `.pi/skills`, and configured/package skill sources. Lite checks standard roots, including nested skills with ordinary declared names, and known Superpowers extension/package/bootstrap locations. It conservatively ignores skill ignore-filters when checking collisions. Arbitrary custom skill sources, complex YAML name encodings, dynamically registered resources, and extension behavior are outside this audit. Review Pi's startup diagnostics if you add extra sources. Pi's [skill documentation](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md) describes manual invocation and discovery.

## Antigravity CLI paths

Use `python superpowers-lite.py --only antigravity`. CLI detection looks for `agy`. Lite installs into the shared `~/.gemini/config` profile, so other Antigravity surfaces can also discover the skills. The entries use the same slash commands as Claude Code and OpenCode v1.

Lite ignores `ANTIGRAVITY_CONFIG_DIR` because `agy` doesn't honor that variable. If it's set, Lite prints a notice during a normal Antigravity installation or uninstall. Use `--home <temporary-directory>` for isolated installer tests.

If the original Antigravity adapter installed entries into a custom directory using `ANTIGRAVITY_CONFIG_DIR`, the new installer refuses to retarget the existing ownership record. First use the installer from commit `9737b5c` with the original environment and `--only antigravity --uninstall`, then unset the variable and install with the current version. Preserve or reconcile any user-modified owned files before uninstalling. Default-path installations update normally.

The 13 Antigravity-specific regression tests cover the audited rule/skill roots, plugin conflicts, ignored override, preservation of existing instructions, modified entries, repeated installation, and uninstall. For 2.2.1, the full 114-test suite passed on WSL Ubuntu and passed on Windows with five symlink-privilege skips. Native CLI 1.2.16 checks passed for all 13 entries, global instruction loading, manual-only discovery, repeated installation, and uninstall. Selected live-model trials also passed; see [the Antigravity evaluation](tests/ANTIGRAVITY_EVALUATION.md) for exact coverage, test setup failures, and limitations.

## Migrate the original installer

```text
python superpowers-lite.py --audit
python superpowers-lite.py --only codex,opencode,claude,pi,antigravity --migrate-legacy --dry-run
python superpowers-lite.py --only codex,opencode,claude,pi,antigravity --migrate-legacy
```

Include every affected harness because the original layout was shared. Migration recognizes legacy ownership markers, removes verified shared entries and Claude links/copies, replaces old `ask` rules for those entries, and removes Lite's old marked prompt/shell blocks. The new scoped workflow reminder is installed independently unless disabled. Previous files remain in transaction backups. It refuses unrelated or unrecognized entries.

Known full Superpowers plugins, hooks, discoverable full-library aliases and unmarked bootstrap instructions block installation. Disable them through their original harness or installer first. Lite checks global and custom config locations, the current directory and its ancestors. For Codex, this includes [project hooks](https://learn.chatgpt.com/docs/hooks) in both `.codex/hooks.json` and `.codex/config.toml`. It checks standard skill roots for both `superpowers` and `using-superpowers`, including OpenCode's singular `skill` directory. The audit can't cover other repositories, organization-managed policy, arbitrary launcher instructions or custom plugin behavior.

Lite checks nested skill directories for Codex, OpenCode and Pi. Codex and OpenCode v1 can find skills inside another skill's directory. OpenCode v2 and Pi stop at the first `SKILL.md` in each branch of the tree. If you have a `SKILL.md` directly in either harness's global `skills` directory, move it into its own subdirectory so the harness can find the Lite entries.

Lite checks ordinary `name` fields in skill frontmatter for Codex, Antigravity, OpenCode v1 and Pi. OpenCode v2 uses the directory or standalone Markdown filename as the skill ID. Setting `OPENCODE_CONFIG_DIR` leaves the default OpenCode skill directories in the search path, so Lite checks both locations.

In OpenCode v1, a [custom command](https://opencode.ai/v1/docs/commands/) takes precedence over a skill with the same name. Lite checks the `command` setting in OpenCode config files and Markdown files under `command/` and `commands/`. If a name conflicts, rename the command or pass a different `--name-prefix` to Lite. OpenCode v2 uses separate names for commands and skill mentions.

An audit without an OpenCode version checks both naming conventions and assumes current Claude fallback behavior. Pass the full `--opencode-version` if you're checking an older release. Use `--dry-run` to check your selected command names for conflicts before installing.

For Antigravity, the bootstrap audit includes `~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md`, the equivalent files in `~/.gemini/config`, and modular rules in `~/.gemini/config/rules` and `~/.gemini/antigravity-cli/rules`. It also checks project/ancestor `GEMINI.md` and customization-directory instructions/rules. These additional files are inspected, not rewritten; the managed reminder stays in `~/.gemini/config/AGENTS.md`. See the [Antigravity rule locations](https://www.antigravity.google/docs/rules/).

Antigravity skill collision checks cover `~/.gemini/config/skills`, `~/.gemini/antigravity-cli/skills`, `~/.gemini/skills`, the shared `.agents/skills` root, and project/ancestor customization roots. Known full Superpowers plugins and bootstrap skill directories are also rejected under the global Antigravity roots. Arbitrary paths registered through customization JSON files and plugins with unrelated names remain outside this audit. The [CLI skill documentation](https://www.antigravity.google/docs/skills/#cli-skill-locations) identifies the dedicated CLI directory.

The original Windows installer used `setx OPENCODE_DISABLE_CLAUDE_CODE_SKILLS 1` without recording ownership or the prior value. If you know that value came from the old installer, remove it explicitly:

```powershell
[Environment]::SetEnvironmentVariable('OPENCODE_DISABLE_CLAUDE_CODE_SKILLS', $null, 'User')
Remove-Item Env:OPENCODE_DISABLE_CLAUDE_CODE_SKILLS -ErrorAction SilentlyContinue
```

Restart terminal/IDE parent processes afterward. During migration Lite removes its original Linux shell blocks and exact owned fish file. If a shell block is incomplete or edited, migration stops so you can review it. Existing shells retain their environment until restarted or `unset OPENCODE_DISABLE_CLAUDE_CODE_SKILLS` is run. Unmarked launcher settings require manual correction. New Lite installs never set this variable.

## Uninstall and recovery

```text
python superpowers-lite.py --uninstall --only codex
python superpowers-lite.py --uninstall --prune
```

Uninstall removes entries recorded in the manifest and restores settings that still have the values Lite wrote. It leaves your changes in place, including config files you cleared. If you edited a public entry, save your changes elsewhere and restore the original before updating or uninstalling.

Old sessions may still refer to a private library. Close those sessions before using `--prune`, which removes unused libraries after verifying their contents. You can uninstall without pruning and run `python superpowers-lite.py --uninstall --prune` later, once you've removed the last harness. **Omitting `--only` during uninstall removes Lite from every remaining harness.** Manifests and transaction backups remain for inspection.

Every install builds and validates its complete plan before applying changes. Lite rechecks entries, config files and the ownership manifest for changes during planning. It stages files beside their destinations, replaces them using same-volume renames and rolls back ordinary failures. A lock covers ownership reads, planning, and application to prevent overlapping installers. Dry runs acquire a temporary lock, then remove it without changing installed files; newly created empty store directories are also removed. If the process is interrupted, first ensure no installer remains active, then run:

```text
python superpowers-lite.py --recover
```

Recovery rolls back an incomplete transaction or finishes archiving backups for a committed one. Rollback stops if it would overwrite a later edit. Recovery checks both pending and archived backups against the journal. If a required backup is missing, changed or conflicts with an existing archive, Lite keeps the lock. Review the paths in the error before retrying.

The transaction journal maps original paths to backups under `~/.local/share/superpowers-lite/transactions/<id>/backups/<index>`. For a symlink, `<index>.link.json` records the original path and link target. Backups can contain private configuration. Lite doesn't revert earlier successful transactions or guarantee recovery from power loss.

## Supported subset and remaining tradeoffs

- Manual entry is a harness discovery/invocation policy, not a security boundary. A model with general file access can read private files if directed to them. Higher-priority project/agent permissions and custom skill sources can override global controls or introduce collisions outside the checked standard paths.
- Chaining reads upstream skill bodies directly. This preserves workflows and bundled helper assets but does not recreate arbitrary harness-specific substitutions, skill hooks, or context isolation. The audited source uses the supported subset; future behavioral frontmatter requires a deliberate adapter update.
- Use Claude Code in normal mode. In 2.1.341, `--bare` passed the slash command to the model as plain text and skipped the global reminder. In 2.1.181, it reported an unknown command.
- Bash, Git, and Unix utilities are needed for upstream shell workflows. On Windows use Git Bash or WSL, translating Windows paths when crossing into WSL. Install separately inside WSL if the harness itself runs there. Optional brainstorming visualization needs Node. If Windows refuses the visual server's randomly chosen port with `listen EACCES`, set `BRAINSTORM_PORT` to an available local port before starting it again. The installer does not install those runtimes or rewrite upstream workflows for PowerShell.
- The optional `writing-skills/render-graphs.js` helper needs Node and Graphviz (`dot`). It writes a `diagrams` directory inside the skill you give it. Copy the input skill to a working directory first if it's in Lite's private library. Editing that library will block updates and pruning.
- Existing explicit harness settings can disable skills, restrict private-file access, or prohibit subagents. Lite does not bypass those policies. Workflow and model compliance are not guaranteed by installer tests.

## Verification performed

### Lite 2.3.5 with Superpowers 7.1.0

On December 12, 2026, the upgrade test started with Lite 2.2.2 and Superpowers 6.4.1 in temporary homes on Windows and Ubuntu. It upgraded to Lite 2.3.3 with the default entries, then installed all 13 skills per harness with 2.3.4 and again with 2.3.5. With both OpenCode adapters, each dry run left the home unchanged and repeating the 2.3.5 install made no changes. Uninstall with `--prune` removed all 65 entries and unused bundles, restored the original Codex settings and preserved the existing Claude instructions.

| Check | Result |
|---|---|
| Ubuntu under WSL, Python 3.14.4 | All 170 tests passed. |
| Windows, Python 3.11.9, 3.12.10 and 3.13.3 | Each run passed 164 tests. Windows skipped five symlink checks and one POSIX permissions check. All six passed on Ubuntu. |
| Upstream compatibility | The updater accepted a prose addition to each of the 51 bundled Markdown files. Regression tests caught renamed and missing prompt fields and a changed Bash example inside a reviewer prompt. |
| Windows Git Bash and Ubuntu Bash | The pinned download installed successfully. The helpers separated same-name plans, extracted a single task, wrote a review diff and returned a failing test's exit code without changing the ledger. |
| Windows, Node 24.16.0 and Graphviz 16.1.2 | The visual companion served a test screen with the upstream version. The graph renderer produced individual and combined SVGs. |
| Codex 0.177.3 and Claude Code 2.1.341 | Ordinary prompts omitted the manual entries. Explicit invocation loaded the brainstorming entry. Codex read the override file and accepted all seven subagent effort settings in separate prompt checks. |
| OpenCode 1.18.30 and 1.19.6 on Windows | Three stable entries. The brainstorming command expanded without advertising the skill to the model. The prompt included the global reminder and existing Claude rules. |
| OpenCode 2.0.4, 2.0.16, 2.3.1 and 2.5.1 on Windows, 2.5.1 on Ubuntu | The installer printed the right `@` mentions for all three skills. Direct activation and a prompt with the terminal's structured skill mention both loaded the brainstorming entry. On 2.3.1 and 2.5.1, an ordinary prompt included the global reminder and existing Claude rules without advertising the skill. |
| Pi 0.79.9 and 1.10.0 | Manual expansion worked with command discovery disabled, with and without a test delegation extension. Pi loaded the reminder from `CLAUDE.md` on 0.79.9 and `AGENTS.override.md` on 1.10.0. Uninstall preserved existing rules and settings. |
| Antigravity CLI 1.5.30 | All 13 commands expanded. The CLI read each private skill and the platform notes in full. Reinstall and uninstall passed. |

The CLI checks used local mock providers or Pi's in-memory transport. The live-model evaluations below cover earlier releases.

### Earlier releases

For 2.2.2, [the cross-model evaluation](tests/MODEL_COMPARISON_EVALUATION.md) records live Codex trials with GPT-6-Luna and GPT-5.6-Terra at medium effort. After targeted instruction fixes, Terra passed all 17 task objectives: 13 skill milestones, two manual-only controls, complete TDD, and complete delegated development through review, cleanup, and finishing. Minor Git-state/reporting inaccuracies remained. Both Luna versions still showed procedural misses in targeted long-workflow trials. These are individual samples, not reliability estimates or full projects for every skill.

The 2.2.2 regression suite passed 117 tests on WSL Ubuntu; Windows ran 117 with five symlink-privilege skips and no failures. Native Codex, OpenCode v1, Claude, Pi, and Antigravity integration checks also passed. OpenCode v2 was not rerun because its optional local binary fixture was unavailable.

The 2.2 portable suite passed all 101 tests on WSL Ubuntu. Windows skipped five symlink checks and passed the rest.

All installer tests use temporary homes. The table below records historical checks for the original 2.0 implementation; it is not a claim that every integration check has been rerun for each subsequent change.

| Check | Result |
|---|---|
| Python regression suite | 40 passed on Windows Python 3.13.3 and WSL Ubuntu Python 3.14.4 |
| Codex CLI 0.156.1, Windows | Three private user-scope entries, no parse errors; ordinary debug prompt hides them; actual explicit invocation expands the entry through a localhost mock Responses endpoint |
| OpenCode 1.18.30, Windows | Three stable entries across repeated discovery; explicit slash expands despite model skill deny; not advertised in the captured model request |
| Claude Code 2.1.181, Windows | Ordinary prompt hides entries; explicit slash expands the entry through a localhost mock Anthropic endpoint |
| OpenCode 2.0.16, WSL | Three stable entries, native `autoinvoke: false`, explicit activation appends the entry with inference disabled |
| Pinned upstream download, WSL | Install, directly executable task-start/task-done/review-package helpers, paths with spaces, and failing test exit-code propagation all passed |

The v2 API can return a catalog before plugin activation finishes; its smoke test uses a persistent local server and waits for discovery. Codex's `debug prompt-input` does not itself expand `$skill`; actual `exec` against the mock endpoint verifies that path. These are native registration/prompt integration checks, not a paid model run through an entire Superpowers project.

Baseline real GPT-5.6-Luna checks are documented in [tests/LUNA_EVALUATION.md](tests/LUNA_EVALUATION.md). All 13 Codex entries delivered their complete private skill bodies; 12 of 13 first-milestone trials passed. One reviewer-dispatch trial failed on model override selection and passed a separate diagnostic with explicit model inheritance. A complete TDD task passed. A longer SDD task produced verified code and completed reviews but skipped its final skill handoff and workspace cleanup. The opt-in `tests/live_skill_checks.py` runner uses disposable projects and temporary homes, consumes authenticated model usage, and records tool traces for manual grading. These results do not establish OpenCode or Claude live-model reliability.

Version 2.1 reminder checks: 90 portable tests passed on WSL Linux; Windows passed with four file-symlink privilege skips. Native mock-provider checks confirmed global reminder loading in Codex, OpenCode v1, and Claude, including Codex override precedence and preservation of OpenCode's existing Claude fallback. A live Luna control remained manual-only; an SDD rerun with explicit model inheritance loaded the finishing skill, cleaned up, and presented the prescribed choices. This is one successful controlled trial, not a reliability estimate; see the evaluation report for the stopped wrong-model attempt and remaining limitations. The OpenCode v2 fixture was unavailable for that run.

## Run the checks

Run the portable regression suite with `python -m unittest discover -s tests -v`. It generates its own temporary source fixtures and requires no downloads or installed harnesses. Run it on Linux or WSL to include the POSIX permission check and any symlink tests Windows skips.

The optional native checks use an upstream checkout at `.superpowers-review/upstream`. `tests/native_harness_checks.py` accepts `--source <checkout>` and `--output <directory>`. It runs the Codex, Claude and OpenCode v1 checks for the CLIs it finds. If your default OpenCode is v2, set `SUPERPOWERS_TEST_OPENCODE` to the v1 executable for this test. The fixtures and reports are untracked.

For OpenCode v2, run `python tests/v2_native_check.py --binary <path-to-executable>`. Point it at the native `opencode` or `opencode.exe` file. A package manager's launcher can leave the test server running after the check exits. Without `--binary`, the check looks in `.superpowers-review/opencode-v2-bin/`.

The helper check downloads the pinned archive and installs it in a temporary home. It checks that the updater can parse every bundled Markdown file and runs the plan helpers in a disposable Git repository. Run the command for your platform.

```sh
# Linux or WSL
python3 tests/upstream_linux_check.py

# Windows with Git Bash
python tests/upstream_linux_check.py --git-bash "C:/Program Files/Git/bin/bash.exe"
```

With Node and Graphviz on PATH, add `--visuals` to either command. It renders the two subagent development diagrams separately and together, then starts the brainstorming server on localhost and checks the content and version it serves. It doesn't open a browser.

Pi has a separate offline native SDK check:

```text
python tests/native_pi_checks.py --source <upstream-checkout> --pi-package <installed-pi-coding-agent-package-directory>
```

The Pi check requires Node and the installed Pi npm package. It runs in a temporary home with an in-memory model transport and needs no credentials. A test extension registers a delegation tool so the check can verify that the tool and skills coexist. It doesn't start child agents.

Antigravity has separate native and live-model runners:

```text
python tests/native_antigravity_checks.py --source <upstream-checkout> --output .superpowers-review/antigravity/native
python tests/live_antigravity_checks.py --source <upstream-checkout> --output .superpowers-review/antigravity/live
```

Both require `agy` on PATH and use temporary homes. The native runner uses a localhost scripted Gemini endpoint with a fake key; it asserts command expansion, complete private-file reads, and lifecycle behavior. The live runner consumes authenticated model usage through the existing OS keyring login and records synthetic-project workflow trials for manual grading. It requires Git, Python, and Bash, and adds command permissions only to its temporary profile. Output directories must be new. See [tests/ANTIGRAVITY_EVALUATION.md](tests/ANTIGRAVITY_EVALUATION.md) for results and reproduction details.
