---
name: collibra-glossary
description: "Migrates Collibra reference data, KPIs/dimensions and the business glossary into Snowflake: reference tables from Code Sets, a semantic view for metrics, and Business Glossary (Private Preview) domains, terms, metrics, policy concepts and relationships, drafted first and approved by fully qualified name only. Use when: moving Collibra Business Terms, KPIs, Code Sets or glossary statuses to Snowflake, approving migrated glossary terms. Triggers: collibra glossary, business glossary, business terms, KPI, semantic view, reference data, code set, SYSTEM$GET_GLOSSARY_SUMMARY, approve glossary, APPLY_07, APPLY_08, APPLY_09, APPLY_12."
---

# collibra-glossary

## Purpose
Apply generated files:
- `APPLY_07_REFERENCE_DATA.sql`: Collibra Code Sets to `REF_<CODESET>` tables (`reference_data.table_prefix`)
  and, if `allowed_values_tag: true`, a `<CODESET>_CODE` tag with ALLOWED_VALUES.
- `APPLY_08_SEMANTIC_VIEW.sql`: KPIs and Business Dimensions to `glossary.semantic_view.name`
  over `base_table`.
- `APPLY_09_GLOSSARY_DRAFT.sql`: glossary domain, items (TERM, METRIC, POLICY_CONCEPT per `glossary.kinds`),
  synonyms (folded "Synonym of X" terms), representations (DESCRIBES columns, RELATED_SEMANTIC_VIEW) as drafts.
- `APPLY_12_GLOSSARY_APPROVE.sql`: approve Accepted/Approved terms by FQN, then relationships, then retire Obsolete.

## Prerequisites
- `collibra-migrate` applied (01-05). Base table for the semantic view exists.
- Business Glossary is Private Preview and must be enabled on the account. Check:
  ```sql
  SELECT SYSTEM$GET_GLOSSARY_SUMMARY();
  ```
  An unknown-function error means the account is not enabled; apply 07 and 08 only and skip 09/12.
- Role able to create tables/semantic views in the target schema and to call the glossary SYSTEM$ functions.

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

## Facts that shape the SQL
- `SYSTEM$APPROVE_ALL_GLOSSARY_*` with no arguments approves the WHOLE ACCOUNT draft queue, including
  other teams' drafts. The kit never calls it without arguments; it approves by FQN `'Domain.Term'` only.
- Term names resolve globally across domains. Always reference items by FQN `'Domain.Term'`.
- Relationships can only be approved after both endpoint terms are approved; file 12 orders them accordingly.
- Collibra status mapping (`glossary.status_actions`):
  Accepted/Approved -> approve; Candidate -> stays draft for steward review in Snowsight;
  Obsolete -> approved then retired (status DELETED, not served to Cortex).
- SYSTEM$ glossary functions return a JSON envelope. `apply_migration.py` reports `error:true` as a failure
  and treats "already exists" as idempotent success.

## Steps
1. Review `generated/APPLY_07_REFERENCE_DATA.sql` and `APPLY_08_SEMANTIC_VIEW.sql` (dimensions, metrics,
   primary key `glossary.semantic_view.primary_key`).
2. Review `generated/APPLY_09_GLOSSARY_DRAFT.sql`: domain name `glossary.domain`, item kinds, synonyms,
   representations. Confirm the domain name is unique in the account.
3. Dry-run:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 07,08,09
   ```
4. Apply drafts after confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 07,08,09 --apply
   ```
5. Verify drafts:
   ```sql
   SELECT SYSTEM$GET_GLOSSARY_SUMMARY();
   SHOW SEMANTIC VIEWS IN SCHEMA <database>.<schema>;
   SELECT * FROM <database>.<schema>.REF_<CODESET> LIMIT 20;
   ```
   Optionally have a steward review the draft queue in Snowsight.
6. Review `generated/APPLY_12_GLOSSARY_APPROVE.sql`: every approve call must carry an FQN argument.
7. Approve after confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 12 --apply --approve-glossary
   ```
8. Verify with `SELECT SYSTEM$GET_GLOSSARY_SUMMARY();` and check `exports/apply_results.json` for `error:true`.

## Stop points
- Before step 4: confirm the glossary domain and the draft contents.
- Before step 7: explicit confirmation to approve. Approved items become visible to Cortex and to users.
  Refuse any edit that removes the FQN argument from an APPROVE_ALL call.

## Outputs
- Snowflake: `REF_*` tables and code tags, semantic view, glossary domain with draft then approved items,
  relationships, retired Obsolete terms; Candidate terms left in draft.
- `[WORK]/exports/apply_results.json`

## Troubleshooting
- Unknown function `SYSTEM$GET_GLOSSARY_SUMMARY`: account not enrolled in the Private Preview.
- Term resolves to the wrong domain or "ambiguous": a bare term name was used; regenerate (the generator
  emits FQNs) and do not hand-edit to bare names.
- Relationship approval fails: an endpoint term is still draft (Candidate, or failed earlier). Approve the
  term or drop the relationship, then re-run `--only 12`.
- "already exists" in results: idempotent success, no action.
- Semantic view creation fails: base table or columns renamed; fix `glossary.semantic_view` and regenerate.

## Follow-up curation
After migration, curate the glossary (new terms, relationships, Candidate reviews) with the bundled Cortex
Code `business-ontology` skill, the documented authoring surface, or in Snowsight. Do not re-run file 09
over curated content without reviewing the diff.

## Related skills
- Step 3 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-migrate` (before), `collibra-protect` (policy concepts), `migration-reconcile`.
