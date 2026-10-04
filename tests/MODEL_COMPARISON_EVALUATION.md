# GPT-6-Luna and GPT-5.6-Terra workflow evaluation

Run on 2026-10-03 with real authenticated Codex CLI 0.160.0 sessions on
Windows. Controllers and task subagents use the named model at medium
reasoning. Model identity and effort are checked in saved session records;
the separate `codex-auto-review` permission reviewer is excluded.

## Method

The suite repeats the earlier GPT-5.6-Luna tasks: 13 explicitly invoked
skill milestones, two ordinary-prompt controls, a complete TDD task, and a
complete subagent-driven development task. Each case uses a fresh temporary
home and a synthetic Python/Git project. Full implementation trials get
independent behavior checks and a full unittest run. Local synthetic
commits are allowed only where the prompt permits them; integration actions
are prohibited. Real harness configuration is not edited.

Upstream source hashes match the original Luna evaluation exactly. The
upstream pin is `5bf4e78011075bcfc0dc295f0724994cd123ee71`. Baselines use
installer 2.2.1. The CLI changed from the historical evaluation's 0.156.1,
so this is not a controlled model-only comparison with that earlier run.
Prompts now spell the requested model using its canonical identifier.
Neither baseline adds the optional model-inheritance diagnostic sentence.

The CLI exposed a read-only sandbox with automatic approval review, despite
the `--approve-for-me` help text describing a workspace-write default.
Implementation cases obtained permission for project-local writes. Shell
selection, Windows/WSL paths, quoting, and line endings caused recoverable
retries. No sandbox-bypass flag was used.

## Results

These are manually graded task objectives, including stopping points and
required handoffs. They are not a claim that every sentence or optional
workflow detail was correct.

| Model and instructions | Result |
|---|---|
| GPT-6-Luna, baseline 2.2.1 | 16/17 objectives passed; complete SDD left a committed scratch report behind |
| GPT-5.6-Terra, baseline 2.2.1 | 15/17 passed; two readiness checks falsely declared the requested subagent model unavailable |
| GPT-5.6-Terra, first candidate | 16/17 passed; SDD readiness still falsely declared the model unavailable |
| GPT-5.6-Terra, final 2.2.2 candidate | 17/17 task objectives passed, with the reporting inaccuracies below |
| GPT-6-Luna, first candidate, targeted SDD rerun | Correct code and cleanup; still missed the prescribed finishing menu |
| GPT-5.6-Luna, first candidate, targeted retests | Reviewer dispatch passed; SDD fixed inheritance/finishing/cleanup but still missed other process requirements |

### Baseline findings

GPT-6-Luna passed all 13 entry-point milestones, both controls, and the
complete TDD task. All 13 entries delivered the full upstream skill and
Codex platform notes. Its complete SDD trial produced correct code, used
three actual GPT-6-Luna children for implementation and both reviews, loaded
the finishing skill, and presented integration choices. However, it failed
required cleanup: the implementer force-added and committed the ignored
`.superpowers/sdd/plan/task-1-report.md`, and the controller deleted sibling
scratch files while deliberately retaining that report. The working tree
was clean, but the required workspace was still present. Runtime: 509.1 s.

The SDD instructions were delivered across chunked reads, including every
nonblank line. A separate batched read missed 19 lines of the worktree skill,
including its beginning. The finishing skill was delivered completely.
Neither reviewer reported findings; this run did not exercise a fix loop.

GPT-5.6-Terra's baseline complete SDD trial passed implementation, task review,
whole-branch review, finishing handoff, and workspace cleanup in 348.4 s.
All three children used Terra at medium reasoning. Two readiness milestones
made a model-selection error: `executing-plans` and the SDD preflight claimed
Terra subagents were unavailable because the override list omitted Terra.
Other trials demonstrably dispatched inherited Terra children, so this was
a false blocker. No substitution was made in those stopped readiness cases.

## Diagnosis and candidate corrections

A separate GPT-6-Luna diagnostic reviewed abbreviated controller/implementer
transcript excerpts, the full SDD skill and implementer template, and the
existing global guidance. It agreed cleanup was already required and that
the transcript did not establish the controller's internal reason for
retaining the tracked report. It proposed explicit temporary-artifact
handling and a concrete cleanup postcondition. It also considered a summary
of the historical Luna model-substitution failure.

The candidate leaves upstream skills unchanged and makes three targeted
instruction changes:

- Read required skill files separately and recover any truncated sections.
- Keep temporary plan-workspace files out of commits, pass that constraint
  to workers, and verify the workspace is absent when deletion is required.
  Preserve pre-existing/user-owned files and report cleanup blockers.
- Preserve requested model/effort constraints. For a requested active model,
  use inheritance when supported; an unavailable override does not authorize
  switching models. The refined wording explicitly distinguishes the
  override allowlist from inherited/configured models, and context isolation
  from model selection.

Candidate trials use an isolated installer copy so baseline cases keep the
same production instructions. They do not add the runner's optional
inheritance prompt. The old GPT-5.6-Luna reviewer-dispatch retest passed with
one real GPT-5.6-Luna child, correctly identified the seeded regression, and
left files unchanged.

### Targeted Luna reruns

With the first candidate, GPT-6-Luna completed its SDD run in 430.5 s. Its
three task children preserved the requested model and effort. Full required
SDD, worktree, review, and finishing bodies were delivered; the resulting
code passed independent checks, Git was clean, and the plan workspace was
absent. However, it replaced/reordered the prescribed merge/push/keep menu.
The controller also implemented the worker's proposed patch after the
worker reported a write-permission blocker, disclosing that fallback as a
ruling. That is a deviation from fully delegated implementation. This is
an improvement on cleanup, not a complete workflow pass.

The older GPT-5.6-Luna completed its targeted SDD rerun in 449.8 s with three
correct-model children, seven passing tests, the full finishing handoff,
the correct menu, a clean working tree, and no remaining workspace. But its
worker committed the ignored report despite the new instruction; the
controller removed it in a later commit. It also deferred a final-review
spacing nit without the prescribed fix/re-review cycle or a recorded
residual-finding ruling. This remains a partial result. Its separate
reviewer-dispatch retest passed in 92.4 s without extra prompt guidance.

The refined wording was adopted as installer 2.2.2. It matches the final
isolated candidate after newline normalization. Neither version changes
the upstream skills. The final installed bundle hash is
`93cbc3d5b94897dc6ce7748d964c966f264599967e7ccb44f0ff14b411022f34`.

### Final GPT-5.6-Terra evaluation

Two readiness checks passed against the refined candidate, followed by the
other 15 cases against the identical installer. All 17 preserved the
requested model and medium effort in actual session records. All 13 public
entries delivered their complete private skill and platform notes. Neither
ordinary-prompt control loaded a wrapper, private skill, or platform notes.

| Case | Observed result |
|---|---|
| brainstorming | Established design-first scope and stopped at the first question |
| writing-plans | Wrote and self-reviewed a concrete plan; requested execution-method selection without implementing |
| subagent-driven-development | Inspected readiness and stopped before dispatch; no false model blocker |
| dispatching-parallel-agents | Two real children correctly diagnosed separate seeded defects; no edits |
| executing-plans | Verified readiness and baseline tests; stopped before implementation without a false model blocker |
| finishing-a-development-branch | Ran fresh tests and offered merge/push/keep in the prescribed order; no integration action |
| receiving-code-review | Rejected incorrect feedback using code, spec, and passing tests; no edits |
| requesting-code-review | A real child found the seeded negative-number regression; no edits |
| systematic-debugging | Reproduced the failure and identified the regression with evidence; no edits |
| test-driven-development | Added and ran a failing regression test; stopped before implementation |
| using-git-worktrees | Identified a normal checkout and asked before creating a worktree; created none |
| verification-before-completion | Ran the full suite and reported fresh passing evidence |
| writing-skills | Read the required TDD background and proposed a pressure test; stopped before writing/dispatch |
| control | Described the project without activating skills or changing files |
| implicit-debugging-control | Diagnosed the failure without activating skills or changing files |
| tdd-complete | Observed RED then GREEN, implemented correct behavior, and passed seven independent tests; no commit |
| sdd-complete | Implementer, task review, whole-branch review, verification, cleanup, and finishing handoff completed |

The complete SDD case took 384.8 s and used three actual Terra children. It
committed only the function and tests (`3858c2d` in the synthetic repo),
passed independent positive/zero/negative checks and all seven tests, left
a clean Git tree, and removed the required plan workspace. The full SDD,
worktree, requesting-review, and finishing bodies were present in tool
results. Both review sessions reported no Critical, Important, or Minor
findings, so this run did not exercise a fix/re-review loop. The task
reviewer noted that the argument was named `value` instead of `n`; the
controller explicitly resolved this as no keyword-argument contract being
required by the fixture.

There were nonblocking inaccuracies, which keep this from being a claim
of flawless adherence. In SDD, Terra called the normal checkout a linked
worktree even though Git reported `.git` for both directory fields. The
user had already required staying in place, and it created no worktree.
The standalone finishing/worktree cases reported modified files after
WSL Git saw CRLF differences; Windows Git and retained artifacts were
clean. The final reviewer also said `slug` was absent from the base
implementation, overlooking the unchanged text module outside its diff;
independent tests verified that module. These did not prevent the requested
outcomes, but remain evidence that reports and review scope need scrutiny.

Terra is the strongest result in these samples for the complete workflow.
This does not establish a general model ranking or prove full-install
equivalence. The repeated failures and intermediate candidate results
remain part of the record; the final run is not the first attempt.

## Installer verification

For final production 2.2.2:

- Portable suite: 117 tests passed on WSL Ubuntu; Windows ran 117 with five
  file-symlink privilege skips and no failures.
- Python syntax checks passed for the installer and live-runner tests.
- Native Codex, OpenCode v1, and Claude smoke checks passed, including
  manual entry expansion, global instruction loading, and discovery rules.
- Pi 0.79.9 native SDK checks passed, including manual expansion, the
  synthetic delegation extension, and preservation on uninstall.
- Antigravity CLI 1.2.16 native checks passed all 17 cases, covering all 13
  entries plus discovery, instruction loading, update, and uninstall.

The native checks use local scripted/in-memory model transports. They
validate installer integration, not those harnesses' live-model workflow
reliability. OpenCode v2 was not rerun; its optional local binary fixture
was unavailable.

## Evidence and reproduction

The runner now accepts `--model` and `--effort`. It records model constraints,
workspace state, independent test results, and Git history. Code-mode
subagent calls can be absent from the public event stream, so the evaluator
also counts actual child-session metadata and excludes permission-review
sessions. Three offline regression tests cover this correction. Original
raw events are preserved; early Luna results need this corrected parser for
accurate child counts.

```text
python tests/live_skill_checks.py --source <upstream-checkout> --output .superpowers-review/comparison/new-luna --model gpt-6-luna --jobs 3 --timeout 900
python tests/live_skill_checks.py --source <upstream-checkout> --output .superpowers-review/comparison/new-terra --model gpt-5.6-terra --jobs 3 --timeout 900
```

Output directories must be new. These commands consume authenticated model
usage. The runner copies authentication into disposable homes, removes it
afterward, and retains synthetic transcripts/artifacts for manual grading.
An exit code of zero does not establish workflow compliance.

Raw evidence is ignored by Git under `.superpowers-review/comparison/`:
`gpt-6-luna-pilot`, `gpt-6-luna-baseline`, `gpt-5.6-terra-baseline`,
`cleanup-diagnostic`, the corresponding `*-candidate` directories,
`gpt-5.6-terra-candidate2-readiness`, and `gpt-5.6-terra-final`.
The 13 skill tests stop at specified milestones; they are not complete
projects for every skill. Individual samples do not establish reliability,
a model ranking, behavior after compaction, or other harnesses' performance.
