---
name: collibra-products
description: "Migrates Collibra Data Products and AI Use Cases to Snowflake: DATA_PRODUCT and AI_USE_CASE tags on governed objects, and an internal Marketplace organization listing (share plus listing with approver contact) for each data product. The listing is visible across the organization, so it requires explicit confirmation and --with-listing. Use when: publishing a Collibra data product inside the organization, tagging AI use cases, replacing Collibra data marketplace. Triggers: collibra data product, data product, internal marketplace, organization listing, internal listing, AI use case, share, APPLY_13, with-listing."
---

# collibra-products

## Purpose
Apply `generated/APPLY_13_LISTING.sql`:
- `DATA_PRODUCT` tag (`data_products.tag`) on each object that is part of a Collibra Data Product.
- `AI_USE_CASE` tag (`ai.use_case_tag`) on objects consumed by a Collibra AI Use Case.
- Share (`data_products.listing.share`, e.g. `SH_ORDER_METRICS`) with the product's objects and an internal
  Marketplace organization listing (`listing`, `title`), with the approver contact
  (`approver_contact`, e.g. `CT_DP_COUNCIL`) for access requests.

Collibra data product workflows (access request, approval) are replaced by the listing's request/approval
flow and the ACCESS_APPROVAL contact; they are not migrated as workflows.

## Prerequisites
- `collibra-migrate` applied (01-05), contacts exist.
- Organization account setup that allows internal (organization) listings.
- Role with CREATE SHARE and CREATE ORGANIZATION LISTING (or ACCOUNTADMIN delegated equivalent).
- Shared objects must be shareable (secure views or tables; non-secure views cannot be shared).
- `data_products.listing.enabled: true` in mapping.yaml.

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
1. Review `generated/APPLY_13_LISTING.sql` with the customer:
   - objects added to the share (no raw PII tables unless intended; masking and row policies travel with
     the data but confirm consumers' roles);
   - listing title, description, target accounts/organization scope;
   - approver contact;
   - DATA_PRODUCT and AI_USE_CASE tag values.
2. Dry-run (compile-only; `--with-listing` is required for 13 to be included):
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 13 --with-listing
   ```
3. Apply after explicit confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/apply_migration.py" --mapping config/mapping.yaml --only 13 --apply --with-listing
   ```
4. Verify:
   ```sql
   SHOW SHARES LIKE '<share>';
   DESC SHARE <share>;
   SHOW LISTINGS LIKE '<listing>';
   SELECT * FROM TABLE(<database>.INFORMATION_SCHEMA.TAG_REFERENCES(
     '<database>.<schema>.<object>', 'TABLE'));
   ```
   Open the internal Marketplace in Snowsight and confirm the listing title, description and approver.

## Stop points
- Before step 3: the listing becomes visible to the organization. Confirm scope, objects and approver, then
  run with `--apply --with-listing`. Never add `--with-listing` without explicit confirmation.
- If `collibra-protect` has not been applied and the share contains PII-tagged columns, stop and ask
  whether to apply policies first.

## Outputs
- Snowflake: DATA_PRODUCT / AI_USE_CASE tags, share, internal organization listing.
- `[WORK]/exports/apply_results.json`

## Troubleshooting
- `Cannot share a non-secure view`: make the view SECURE or share the base objects.
- Organization listing not allowed: account is not in an organization with internal listings enabled, or the
  role lacks the privilege; ask the org admin.
- Listing already exists: treated as idempotent; to change content, alter the listing rather than recreate.
- Approver contact missing: `collibra-migrate` file 05 not applied or contact name differs from
  `approver_contact`.
- Consumers see no rows: row access policy entitlements do not cover consumer roles; adjust in
  `collibra-protect`.

## Related skills
- Step 6 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-protect` (apply first when shared data is sensitive), `collibra-quality` (contracts),
  `migration-reconcile`.
