---
name: collibra-start
description: "Guided start for the Collibra to Snowflake Horizon Context migration. Shows progress, then loads each migration skill in the required order (assess, migrate, glossary, protect, quality, products, lineage, reconcile) and asks the user to confirm before starting each step and to sign it off before moving on. Resumes where the last session stopped. Use when: starting or resuming a Collibra migration, presenting the kit, asking what to do next or where the migration stands. Triggers: start collibra migration, collibra-start, migrate collibra to horizon, guided migration, walk me through the migration, next migration step, migration status, resume migration."
---

# collibra-start

## Purpose
Run the whole migration as one guided session. This skill owns the order and the checkpoints. Each step
skill owns its own commands and its own stop points. Never run a step skill's scripts from here; load the
skill and follow it.

## [ROOT] and [WORK] resolution
Walk up from this SKILL.md's directory (max 3 levels) until a directory containing
`scripts/migration_status.py` is found; that is [ROOT]. [WORK] holds `config/`, `exports/`, `generated/`:
[ROOT] for a repo checkout, otherwise the user's working directory (`COLLIBRA_KIT_WORK` overrides).
If [ROOT] is under `~/.snowflake/cortex/plugins/` or `remote-cache/`, [WORK] must not be inside [ROOT].

```bash
PY="[ROOT]/.venv/bin/python"; [ -x "$PY" ] || PY=python3
cd "[WORK]"
"$PY" "[ROOT]/scripts/migration_status.py"
```

## Order
| # | Phase | Skill to load | Gate |
|---|---|---|---|
| 1 | assess | `collibra-to-horizon:collibra-assess` | Cannot be skipped. Ends with confirmed `mapping.yaml` |
| 2 | migrate | `collibra-to-horizon:collibra-migrate` | Generates all SQL; applies 01-05. Required by 3-6 |
| 3 | glossary | `collibra-to-horizon:collibra-glossary` | 09/12 need Business Glossary enabled; else 07-08 only |
| 4 | protect | `collibra-to-horizon:collibra-protect` | 11 needs `--with-policies` and explicit approval |
| 5 | quality | `collibra-to-horizon:collibra-quality` | Enterprise Edition (DMFs) |
| 6 | products | `collibra-to-horizon:collibra-products` | 13 needs `--with-listing` and explicit approval |
| 7 | lineage | `collibra-to-horizon:collibra-lineage` | PAT with INGEST LINEAGE |
| 8 | reconcile | `collibra-to-horizon:migration-reconcile` | Runs last; loops back to the failing phase |

Phases 3-7 may be skipped by the user. Phases 1, 2 and 8 may not.

## Workflow

### Step 0: Orient
1. Resolve [ROOT] and [WORK]. If no working directory exists yet (plugin install, new customer), ask the user
   for one (default `~/collibra-migration`), create `config/ exports/ generated/` there and `cd` into it.
2. Run `migration_status.py` and show the eight-row table to the user as is.
3. **⚠️ STOP.** Use `ask_user_question`:
   - **Start at NEXT** (the first phase not `done` or `skipped`). Recommended.
   - **Start over from assess**: only re-runs steps; it never drops anything in Snowflake.
   - **Jump to a specific phase**: allowed only if every earlier phase is `done` or `skipped`.
     Otherwise name the blocking phase and offer to start there instead.
   - **Status only**: stop here.

### Step 1..8: Run one phase (repeat for each phase in order)
1. **Announce** the phase: number, name, what it covers (from the status table), what it changes in
   Snowflake (or "nothing in Snowflake" for assess), and its gate from the Order table.
2. **⚠️ STOP before starting.** Use `ask_user_question`:
   - **Start this step**
   - **Skip this step**: only for phases 3-7. Ask for a one-line reason, then record it:
     `"$PY" "[ROOT]/scripts/migration_status.py" --mark <phase> skipped --note "<reason>"`
   - **Pause here**: stop the session. Re-running `collibra-start` resumes at this phase.
3. **Load** the phase skill with the `skill` tool (fully qualified name from the Order table) and follow it
   end to end, including every stop point it defines. Dry run before apply, and gated flags
   (`--with-policies`, `--approve-glossary`, `--with-listing`) only after that skill's own explicit approval.
4. **After the skill finishes**, re-run `migration_status.py` and show this phase's row.
   - `done`: continue to 5.
   - `failed` or `partial`: show the errors from the step skill's troubleshooting section. Offer
     **Fix and retry this step** (back to 3, at most 3 attempts), **Mark skipped with reason** (3-7 only), or
     **Pause**. Never advance past a failed phase silently.
   - assess only: after the user explicitly confirms `mapping.yaml` inside `collibra-assess`, record it:
     `"$PY" "[ROOT]/scripts/migration_status.py" --mark assess done`
5. **⚠️ STOP: sign-off.** Summarise what the phase produced (files written, objects changed, counts).
   Then use `ask_user_question`: **Continue to <next phase>**, **Re-run this step**, or **Pause**.
   Only continue on an explicit "continue".

### Step 9: Reconcile loop
`migration-reconcile` drives remediation. For each FAIL row, it names the phase that owns the capability.
Go back to that phase through Step 1..8 (with its stop points), then reconcile again. Stop when the
reconcile row is `done`, or when the user accepts the remaining FAILs as documented gaps. Record that with
`--mark reconcile done --note "<accepted gaps>"`.

### Step 10: Close
Run `migration_status.py` once more and show the final table, plus the paths to
`exports/assessment.md`, `exports/apply_results.json` and `exports/reconcile_report.md`.

## Rules
- One phase at a time. Never load two step skills in the same turn, and never start the next phase
  without the sign-off in step 5.
- The status script decides what is done; do not infer progress from memory or earlier conversation.
- If `mapping.yaml` changes after assess, the status table shows assess and migrate as `partial`.
  Re-confirm the mapping, regenerate the SQL, then re-apply the affected phases in order.
- Customer files go in [WORK] only. Never write under an installed plugin directory.

## Stopping points
- ✋ Step 0: where to start
- ✋ Before every phase: start, skip or pause
- ✋ Every stop point inside the loaded step skill
- ✋ After every phase: sign-off before continuing
- ✋ On any failed or partial phase

## Output
- The migration done in order, with `exports/migration_progress.json` recording the confirmed mapping and
  any skipped phases with reasons.
- `exports/reconcile_report.md` as the final sign-off artifact.
