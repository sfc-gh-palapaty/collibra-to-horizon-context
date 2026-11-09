---
name: collibra-quality
description: "Migrates Collibra DQ rules and data contracts to Snowflake Data Metric Functions: system DMFs (NULL_COUNT, DUPLICATE_COUNT, FRESHNESS, ROW_COUNT) and custom DMFs for Validity predicates, each with an EXPECTATION clause, a DATA_METRIC_SCHEDULE, and a DATA_CONTRACT tag. Use when: moving Collibra Data Quality rules, thresholds, freshness or volume checks, or data contracts to Snowflake. Triggers: collibra dq, data quality, data metric function, DMF, expectation, DATA_METRIC_SCHEDULE, data contract, freshness, row count, null count, duplicate count, APPLY_10."
---

# collibra-quality

## Purpose
Apply `generated/APPLY_10_DATA_QUALITY.sql`:
- `DATA_METRIC_SCHEDULE` on each governed table (`data_quality.schedule`, e.g. `USING CRON 0 6 * * * UTC`).
- Collibra DQ rule dimension -> DMF (`data_quality.dimension_map`):
  Completeness -> `SNOWFLAKE.CORE.NULL_COUNT` (`VALUE = 0`); Uniqueness -> `SNOWFLAKE.CORE.DUPLICATE_COUNT`
  (`VALUE = 0`); Timeliness -> `SNOWFLAKE.CORE.FRESHNESS` (`VALUE <= 86400`); Volume ->
  `SNOWFLAKE.CORE.ROW_COUNT` (`VALUE > 0`, table level); Validity -> custom DMF returning the percentage of
  rows passing the Collibra predicate, expectation from the rule threshold.
- `DATA_CONTRACT` tag on objects governed by a Collibra Data Contract.

Collibra DQ adaptive (ML) rules have no 1:1 mapping. They are listed in the assessment and must be
re-created as explicit DMFs with expectations agreed with the data owner.

## Prerequisites
- `collibra-migrate` applied (01-05).
- Role with `EXECUTE DATA METRIC FUNCTION` on the account, `DATABASE ROLE SNOWFLAKE.DATA_METRIC_USER`,
  and ownership of (or required privileges on) the target tables.
- Enterprise Edition or higher (DMFs).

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
1. List adaptive/ML rules from `exports/assessment.md` and agree with the customer which become explicit DMFs.
   Add them to Collibra or to `data_quality.dimension_map`, then regenerate:
   ```bash
   "$PY" "[ROOT]/scripts/generate_sql.py" --mapping config/mapping.yaml --inventory exports/inventory.json --out generated/
   ```
2. Review `generated/APPLY_10_DATA_QUALITY.sql`: schedule, each DMF + column, each EXPECTATION, custom DMF
   predicates, DATA_CONTRACT tag values.
3. Dry-run:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 10
   ```
4. Apply after confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 10 --apply
   ```
5. Verify attachment immediately:
   ```sql
   SELECT * FROM TABLE(INFORMATION_SCHEMA.DATA_METRIC_FUNCTION_REFERENCES(
     REF_ENTITY_NAME => '<database>.<schema>.<table>', REF_ENTITY_DOMAIN => 'TABLE'));
   ```
6. Verify results after the schedule has run (not before):
   ```sql
   SELECT MEASUREMENT_TIME, TABLE_NAME, METRIC_NAME, ARGUMENT_NAMES, VALUE
   FROM SNOWFLAKE.LOCAL.DATA_QUALITY_MONITORING_RESULTS
   WHERE TABLE_DATABASE = '<database>' AND TABLE_SCHEMA = '<schema>'
   ORDER BY MEASUREMENT_TIME DESC;
   ```
   Compare violations with the last Collibra DQ run for the same rules.

## Stop points
- After step 1: customer signs off on the replacements for adaptive rules (or explicitly defers them).
- Before step 4: confirm the schedule. DMFs run on serverless compute and incur cost per run.

## Outputs
- Snowflake: DMF schedule, system and custom DMFs with expectations, DATA_CONTRACT tags.
- `[WORK]/exports/apply_results.json`

## Troubleshooting
- No rows in `DATA_QUALITY_MONITORING_RESULTS`: schedule has not fired yet, or the role lacks access to
  `SNOWFLAKE.LOCAL`. For a quick test, set a short schedule (e.g. `5 MINUTE`) temporarily.
- `Data metric function ... cannot be added`: the table has no `DATA_METRIC_SCHEDULE`; file 10 sets it first,
  re-run the whole file.
- FRESHNESS fails on a column: needs a TIMESTAMP/DATE column, or use the table-level variant.
- Custom DMF compile error: the Collibra predicate uses non-Snowflake SQL; rewrite it in the inventory or
  mapping and regenerate.
- DMFs on views: supported on regular views but not on all object types; attach to the base table instead.
- Schedule status `SUSPENDED_DATA_METRIC_FUNCTION_DOES_NOT_EXIST_OR_NOT_AUTHORIZED` on a custom DMF: the DMF runs
  as the table owner, which lacks USAGE. File 10 grants it to the owner role from `owners.roles`; regenerate if the
  SQL predates that, or if ownership changed after file 10 ran.

## Related skills
- Step 5 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-migrate` (before), `collibra-products` (contracts on data products), `migration-reconcile`.
