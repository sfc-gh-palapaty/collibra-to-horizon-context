---
name: collibra-protect
description: "Migrates Collibra classification and Collibra Protect policies into native Snowflake governance: SNOWFLAKE.CORE.PRIVACY_CATEGORY and SEMANTIC_CATEGORY tags, a DATA_CATEGORY tag, tag-based masking on CONTAINS_PII, a row access policy driven by a REGION_ENTITLEMENTS table, and REGULATION / GOVERNANCE_POLICY tags. Policies change what users can see, so applying them requires explicit confirmation and --with-policies. Use when: moving Collibra Data Categories, Protect masking or row filtering rules, regulations or standards to Snowflake. Triggers: collibra protect, masking policy, row access policy, tag-based masking, classification, privacy category, semantic category, PII, GDPR, CCPA, APPLY_06, APPLY_11, with-policies."
---

# collibra-protect

## Purpose
Apply generated files:
- `APPLY_06_CLASSIFICATION.sql`: Collibra Data Category -> `SNOWFLAKE.CORE.PRIVACY_CATEGORY`
  (`classification.data_category_map`); column-name substring -> `SNOWFLAKE.CORE.SEMANTIC_CATEGORY`
  (`semantic_category_by_column`, categorized columns only); Collibra category name kept in the
  `DATA_CATEGORY` governance tag.
- `APPLY_11_POLICIES.sql`: masking policy (e.g. `MP_MASK_PII_STRING`) attached to the `CONTAINS_PII` tag so
  every PII-tagged STRING column inherits it; row access policy (e.g. `RAP_REGION`) on the `REGION` column
  backed by `<governance_schema>.REGION_ENTITLEMENTS (ROLE_NAME, REGION)`; `REGULATION` and
  `GOVERNANCE_POLICY` tags on regulated objects.

Collibra Protect pushes policies into Snowflake. After migration Snowflake owns them natively; disable the
corresponding Collibra Protect push for these objects so the two do not fight.

## Prerequisites
- `collibra-migrate` applied (01-05): `CONTAINS_PII` tag and assignments exist.
- Role with APPLY MASKING POLICY, APPLY ROW ACCESS POLICY and APPLY TAG (or ownership of the governance schema).
- Every role in `policies.masking[].unmasked_roles`, `row_access[].exempt_roles` and `entitlements` exists.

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
1. Review `generated/APPLY_06_CLASSIFICATION.sql`. Confirm each PRIVACY_CATEGORY / SEMANTIC_CATEGORY value.
2. Dry-run and apply classification:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 06
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 06 --apply
   ```
3. Review `generated/APPLY_11_POLICIES.sql` with the customer line by line:
   - masking body: unmasked roles, mask value, STRING-only signature;
   - row access body: exempt roles, entitlement rows, protected column;
   - which tables/columns inherit the policies (every column tagged `CONTAINS_PII`).
4. Dry-run policies (compile-only; `--with-policies` is required for 11 to be included):
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 11 --with-policies
   ```
5. Apply after explicit confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 11 --apply --with-policies
   ```
6. Verify as the restricted role (demo values shown; substitute customer roles and objects):
   ```sql
   USE ROLE COLLIBRA_MIG_ANALYST;
   SELECT REGION, CUSTOMER_EMAIL, CUSTOMER_PHONE
   FROM <database>.<schema>.CURATED_ORDERS LIMIT 10;
   -- expect CUSTOMER_EMAIL = '***MASKED***' and only REGION = 'EMEA'
   SELECT DISTINCT REGION FROM <database>.<schema>.CURATED_ORDERS;
   -- expect one row: EMEA
   USE ROLE COLLIBRA_MIG_GOVERNANCE;
   SELECT DISTINCT REGION FROM <database>.<schema>.CURATED_ORDERS;
   -- expect all regions, unmasked email
   ```
7. Confirm policy references:
   ```sql
   SELECT * FROM TABLE(<database>.INFORMATION_SCHEMA.POLICY_REFERENCES(
     REF_ENTITY_NAME => '<database>.<schema>.CURATED_ORDERS', REF_ENTITY_DOMAIN => 'TABLE'));
   ```

## Stop points
- Before step 5: policies change what users can see and can break dashboards and pipelines. State which
  roles lose visibility, get explicit confirmation, and only then run with `--apply --with-policies`.
  Never add `--with-policies` without that confirmation.
- If step 6 shows unexpected results, stop and do not proceed to other skills until resolved.

## Outputs
- Snowflake: classification tags, DATA_CATEGORY / REGULATION / GOVERNANCE_POLICY tags, masking policy on
  the CONTAINS_PII tag, row access policy, REGION_ENTITLEMENTS table.
- `[WORK]/exports/apply_results.json`

## Troubleshooting
- `A policy is already attached` on a column: an existing masking policy blocks tag-based masking; detach it
  or keep it and drop the tag attachment for that column.
- Analyst sees zero rows: entitlement missing for the role, or the role is not the current primary role.
- Analyst sees unmasked data: column not tagged `CONTAINS_PII`, or the role inherits an unmasked role.
- Tag-based masking ignores non-STRING columns: add a policy per data type if needed.
- Invalid PRIVACY_CATEGORY / SEMANTIC_CATEGORY value: values must be Snowflake system categories; fix
  `classification` mapping and regenerate.

## Related skills
- Step 4 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-migrate` (tags), `collibra-glossary` (policy concepts), `migration-reconcile`.
