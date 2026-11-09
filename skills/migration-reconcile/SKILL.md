---
name: migration-reconcile
description: "Reconciles the Collibra inventory against what exists in Snowflake Horizon Context after migration and writes exports/reconcile_report.md with PASS/FAIL per capability (tags, comments, ownership, contacts, classification, reference data, semantic view, glossary, data quality, policies, listing, lineage). Drives a remediation loop: fix mapping or source, regenerate, re-apply the affected file, reconcile again. Use when: validating a Collibra migration, sign-off, finding gaps or drift after apply. Triggers: reconcile, reconciliation, migration report, reconcile_report.md, validate migration, PASS FAIL, sign-off, drift."
---

# migration-reconcile

## Purpose
Run `reconcile.py`, interpret `exports/reconcile_report.md`, and close every FAIL with the customer, or
record it as an accepted gap.

## Prerequisites
- `exports/inventory.json` and confirmed `config/mapping.yaml`.
- At least one apply run (`exports/apply_results.json`); for lineage, `exports/lineage_push_results.json`.
- Snowflake role that can read tag references, policy references, contacts, DMF references, glossary
  summary, listings and `SNOWFLAKE.CORE.GET_LINEAGE` for the target objects.

## [ROOT] resolution
Walk up from this SKILL.md's directory (max 3 levels) until a directory containing
`config/mapping.yaml` AND `scripts/collibra_client.py` is found; that is [ROOT].
If [ROOT] is under `~/.snowflake/cortex/plugins/` or `remote-cache/`, copy `config/mapping.example.yaml`
to the user's working directory and write `exports/` and `generated/` there, never inside the plugin
directory (edits there are lost on update).

[WORK] holds `config/`, `exports/`, `generated/`. Use `[ROOT]/.venv/bin/python` if present, else `python3`.

```bash
PY="[ROOT]/.venv/bin/python"; [ -x "$PY" ] || PY=python3
cd "[WORK]"
```

## Steps
1. Run the reconciliation:
   ```bash
   "$PY" "[ROOT]/scripts/reconcile.py" --mapping config/mapping.yaml
   ```
2. Read `exports/reconcile_report.md`. For each capability note expected (from Collibra), found (in
   Snowflake), and PASS/FAIL.
3. Classify each FAIL:
   - Not applied yet: the file was skipped (e.g. 11 without `--with-policies`, 12 without
     `--approve-glossary`, 13 without `--with-listing`). Route to the owning skill.
   - Apply error: look up the statement in `exports/apply_results.json`; fix per the owning skill's
     Troubleshooting section.
   - Mapping gap: a Collibra value has no mapping (owner, tag key, category). Update `config/mapping.yaml`.
   - Source data issue: wrong FQN or missing attribute in Collibra. Fix in Collibra and re-export
     (`collibra-assess` step 3).
   - Timing: DQ results before the schedule ran; native lineage before ACCESS_HISTORY (~3 hours);
     Power BI hop before the connector sync. Re-run later.
   - Expected Candidate terms still in draft: not a failure if steward review is pending.
   - Documented gap (workflows, comments/ratings, DQ adaptive rules, folder tree): record as accepted.
4. Remediate, regenerate, and re-apply only the affected files:
   ```bash
   "$PY" "[ROOT]/scripts/generate_sql.py" --mapping config/mapping.yaml --inventory exports/inventory.json --out generated/
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only <NN>
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only <NN> --apply
   ```
   Add `--with-policies` (11), `--approve-glossary` (12) or `--with-listing` (13) only when that file is
   in `--only` and the customer confirmed it in the owning skill. For lineage, re-run
   `push_openlineage.py` (see `collibra-lineage`).
5. Repeat steps 1-4 until every capability is PASS or an accepted gap.
6. Hand the final `exports/reconcile_report.md` to the customer as the sign-off artifact, with the list of
   accepted gaps.

## Stop points
- Before any `--apply` in step 4: confirm with the customer which files will be re-applied.
- Before re-applying 11, 12 or 13: follow the owning skill's stop point (policies, glossary approval,
  listing visibility). Do not carry over earlier confirmations.
- Before marking a FAIL as an accepted gap: the customer agrees in writing.

## Outputs
- `[WORK]/exports/reconcile_report.md` (PASS/FAIL per capability)
- Updated `config/mapping.yaml`, `generated/`, `exports/apply_results.json` from remediation runs.

## Troubleshooting
- Every check FAILs: wrong connection, database or schema in `snowflake`; or the role cannot see the
  objects. Check `snowflake.connection` and the current role.
- Ownership FAIL after successful apply: a later `CREATE OR REPLACE` reset owner, tags and comments; re-apply
  01-05 and re-push lineage.
- Glossary FAIL with "unknown function": Business Glossary Private Preview not enabled.
- DQ FAIL with no results: schedule has not fired; check `SNOWFLAKE.LOCAL.DATA_QUALITY_MONITORING_RESULTS` later.
- Lineage FAIL for Snowflake -> Snowflake hops: ACCESS_HISTORY lag; run the transformations and wait.
- Lineage FAIL for Power BI: connector not synced; see `[ROOT]/demo/POWER_BI.md`.

## Related skills
- Step 8 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-assess`, `collibra-migrate`, `collibra-glossary`, `collibra-protect`, `collibra-quality`,
  `collibra-products`, `collibra-lineage`.
