---
name: collibra-migrate
description: "Generates the full set of Snowflake SQL files from the Collibra inventory and mapping.yaml, then reviews and applies the foundational Horizon Context metadata: governance schema, tags (key:value, flags, attributes, domain tags, status tags), object and column comments, ownership grants, and contacts. Dry-run (compile-only) by default. Use when: generating migration SQL, applying Collibra tags, descriptions, owners or stewards to Snowflake. Triggers: generate_sql, apply_migration, collibra tags, collibra descriptions, collibra owners, collibra stewards, contacts, APPLY_01, APPLY_02, APPLY_03, APPLY_04, APPLY_05."
---

# collibra-migrate

## Purpose
Turn `exports/inventory.json` + `config/mapping.yaml` into `generated/APPLY_01..13_*.sql`, then apply
files 01-05. Later skills apply the remaining files.

## Prerequisites
- `collibra-assess` completed and `mapping.yaml` confirmed by the customer.
- Snowflake connection named in `snowflake.connection` with a role that can create the governance schema,
  tags and contacts, and GRANT OWNERSHIP on the target objects (or set `owners.grant_ownership: false`).
- Target objects already exist in `snowflake.database.schema`.

## [ROOT] resolution
Walk up from this SKILL.md's directory (max 3 levels) until a directory containing
`config/mapping.yaml` AND `scripts/collibra_client.py` is found; that is [ROOT].
If [ROOT] is under `~/.snowflake/cortex/plugins/` or `remote-cache/`, copy `config/mapping.example.yaml`
to the user's working directory and write `exports/` and `generated/` there, never inside the plugin
directory (edits there are lost on update).

[WORK] is the directory holding `config/`, `exports/`, `generated/`. Use `[ROOT]/.venv/bin/python` if present, else `python3`.

```bash
PY="[ROOT]/.venv/bin/python"; [ -x "$PY" ] || PY=python3
cd "[WORK]"
```

## Steps
1. Generate all SQL files:
   ```bash
   "$PY" "[ROOT]/scripts/generate_sql.py" \
     --mapping config/mapping.yaml \
     --inventory exports/inventory.json \
     --out generated/
   ```
   Produces `APPLY_01_GOVERNANCE_SCHEMA.sql` through `APPLY_13_LISTING.sql`.
2. Review files 01-05 with the customer:
   - `APPLY_01_GOVERNANCE_SCHEMA.sql`: `<database>.<governance_schema>` and grants.
   - `APPLY_02_TAGS.sql`: CREATE TAG for each mapped key (e.g. DATA_CLASSIFICATION, BUSINESS_DOMAIN,
     CONTAINS_PII, SECURITY_CLASSIFICATION, CERTIFICATION_STATUS), `COLLIBRA_DOMAIN` domain tags and
     `COLLIBRA_STATUS` status tags, then ALTER ... SET TAG on tables, views and columns.
   - `APPLY_03_COMMENTS.sql`: COMMENT on objects and columns from the Collibra Description attribute
     (with `descriptions.prefix` if set).
   - `APPLY_04_OWNERSHIP.sql`: GRANT OWNERSHIP ... COPY CURRENT GRANTS to the role from `owners.roles`;
     direct responsibilities win over inherited ones.
   - `APPLY_05_CONTACTS.sql`: CREATE CONTACT objects and SET CONTACT with purposes STEWARD, SUPPORT,
     ACCESS_APPROVAL.
   Point out anything surprising: ownership transfers on production objects, overwritten comments,
   tag values that differ from existing ones.
3. Dry-run (compile-only, no changes):
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 01,02,03,04,05
   ```
   Read `exports/apply_results.json`; every statement should compile.
4. Apply after confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 01,02,03,04,05 --apply
   ```
5. Spot-check in Snowflake:
   ```sql
   SELECT * FROM TABLE(<database>.INFORMATION_SCHEMA.TAG_REFERENCES_ALL_COLUMNS(
     '<database>.<schema>.<table>', 'TABLE'));
   SHOW TABLES IN SCHEMA <database>.<schema>;          -- owner + comment
   SHOW CONTACTS IN SCHEMA <database>.<governance_schema>;
   ```

## Stop points
- After step 2: customer acknowledges the reviewed files, especially ownership changes.
- Before step 4: explicit confirmation to run `--apply`. Never add `--apply` on your own.
- Do not pass `--with-policies`, `--approve-glossary` or `--with-listing` here; those belong to
  `collibra-protect`, `collibra-glossary` and `collibra-products`.

## Outputs
- `[WORK]/generated/APPLY_01..13_*.sql`
- `[WORK]/exports/apply_results.json` (per-statement status for the run)
- Snowflake: governance schema, tags and tag assignments, comments, ownership, contacts.

## Troubleshooting
- `Object does not exist or not authorized`: the inventory FQN does not match Snowflake, or the role
  lacks access. Fix the object name in Collibra or the mapping, regenerate, re-run.
- `Insufficient privileges to operate on ...` on GRANT OWNERSHIP: current role does not own the object.
  Run as the owning role or set `owners.grant_ownership: false` and regenerate.
- Tag value rejected by ALLOWED_VALUES: an existing tag has a value list; extend it or map the value.
- Owner missing from `owners.roles`: generator skips or flags it; add the mapping and regenerate.
- Re-runs: files are idempotent (IF NOT EXISTS, SET overwrites); re-applying is safe.

## Related skills
- Step 2 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-assess` (before), `collibra-glossary`, `collibra-protect`, `collibra-quality`,
  `collibra-products`, `migration-reconcile`.
