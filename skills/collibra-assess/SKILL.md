---
name: collibra-assess
description: "Step 1 of the Collibra to Snowflake Horizon Context migration kit (run through collibra-start). Sets up Collibra credentials (macOS Keychain or COLLIBRA_PASSWORD), exports one Collibra community to exports/inventory.json and a fit/gap exports/assessment.md, and walks the customer through every decision in config/mapping.yaml before any SQL is generated. Use when: starting a Collibra migration, scoping a Collibra community, building or reviewing mapping.yaml, re-exporting after Collibra changes. Triggers: collibra assess, collibra export, collibra inventory, assessment.md, mapping.yaml, collibra to horizon, migrate from collibra, collibra fit gap."
---

# collibra-assess

## Purpose
Export a Collibra community, show what maps to Horizon Context and what does not, and produce a
confirmed `mapping.yaml`. Every later skill reads that file; nothing downstream runs until it is confirmed.

## Prerequisites
- macOS (Keychain) or the ability to set `COLLIBRA_PASSWORD` in the shell session.
- Collibra user with read access to the target community (REST 2.0, basic auth).
- Python 3.10+ with `pyyaml`.
- No Snowflake access is needed for this skill.

## [ROOT] resolution
Walk up from this SKILL.md's directory (max 3 levels) until a directory containing
`config/mapping.yaml` AND `scripts/collibra_client.py` is found; that is [ROOT].
If [ROOT] is under `~/.snowflake/cortex/plugins/` or `remote-cache/`, copy `config/mapping.example.yaml`
to the user's working directory and write `exports/` and `generated/` there, never inside the plugin
directory (edits there are lost on update).

Call the directory that holds `config/`, `exports/`, `generated/` [WORK] ([ROOT] for a repo checkout,
otherwise the user's working directory). Use `[ROOT]/.venv/bin/python` if present, else `python3`.

```bash
PY="[ROOT]/.venv/bin/python"; [ -x "$PY" ] || PY=python3
cd "[WORK]"
```

## Steps
1. Store the Collibra password once. The command prompts; never pass the password as an argument
   or write it to a file in the repo.
   ```bash
   security add-generic-password -U -a <collibra_user> -s collibra-snowflake -w
   ```
   Alternative (non-macOS, CI): export `COLLIBRA_PASSWORD` in the session from a secret manager.
   The client checks `COLLIBRA_PASSWORD` first, then the Keychain item.
2. Create the working mapping (plugin install or new customer):
   ```bash
   mkdir -p "[WORK]/config" "[WORK]/exports" "[WORK]/generated"
   cp "[ROOT]/config/mapping.example.yaml" "[WORK]/config/mapping.yaml"
   ```
   Fill `source.base_url`, `source.user`, `source.keychain_service`, `source.community`.
3. Export the community:
   ```bash
   "$PY" "[ROOT]/scripts/collibra_export.py" \
     --base-url https://<tenant>.collibra.com \
     --user <collibra_user> \
     --keychain-service collibra-snowflake \
     --community "<Community Name>" \
     --out "[WORK]/exports"
   ```
   Writes `exports/inventory.json` (assets with attributes, tags, status, responsibilities, relations)
   and `exports/assessment.md`.
4. Read `exports/assessment.md` with the customer. Cover:
   - Capability table (row, Collibra asset types, count, Horizon fit).
   - Cross-cutting: distinct tags, responsibility roles, statuses, relation roles.
   - "Unmapped asset types" section: each needs a decision (map, drop, or defer).
   - "Not migrated" section: workflows, comments/ratings, DQ adaptive rules, folder tree.
5. Walk `config/mapping.yaml` section by section and record decisions:
   - `snowflake`: connection, account_identifier, lineage_namespace, database, schema, governance_schema, warehouse.
   - `tags.key_map` / `flag_map` / `attribute_tags`: Collibra tag keys and attributes to Snowflake tag names.
   - `descriptions.prefix`: whether to mark migrated comments.
   - `owners.roles`: every Collibra owner (user or group) to a Snowflake role; `grant_ownership` true/false.
   - `contacts.purposes` and `contacts.people`: Collibra roles to STEWARD/SUPPORT/ACCESS_APPROVAL; people to contact objects (users or email).
   - `classification`: Data Category to PRIVACY_CATEGORY; column substrings to SEMANTIC_CATEGORY.
   - `policies`: masking (tag, unmasked roles, mask value) and row access (entitlements, exempt roles).
   - `glossary`: domain name, kinds, status_actions, relationship_map, semantic_view.
   - `reference_data`, `data_quality` (schedule, dimension_map), `data_products.listing`, `ai`, `lineage`.
6. Cross-check against the inventory: every owner name in responsibilities has an `owners.roles` entry;
   every Collibra tag key has a mapping; every Snowflake object FQN in the inventory exists in the target account
   (ask the customer; this skill does not query Snowflake).

## Stop points
- Before step 3 if the community name, tenant URL, or user is not confirmed by the customer.
- After step 5: show the final `mapping.yaml` diff and ask the customer to confirm it explicitly.
  Do not invoke `collibra-migrate` or run `generate_sql.py` until confirmed. Once confirmed, record it:
  `"$PY" "[ROOT]/scripts/migration_status.py" --mark assess done`

## Outputs
- `[WORK]/exports/inventory.json`
- `[WORK]/exports/assessment.md`
- `[WORK]/config/mapping.yaml` (confirmed)

## Troubleshooting
- `No Collibra password: set COLLIBRA_PASSWORD or run security add-generic-password ...`:
  the Keychain item is missing or `-a`/`-s` do not match `--user`/`--keychain-service`. Re-run step 1.
- `community not found: <name>`: name is exact and case-sensitive; check the Collibra community title.
- HTTP 401/403: wrong password, SSO-only user, or missing community read permission.
- Slow export on large communities: the exporter makes per-asset calls. For very large scopes use the
  Collibra Output Module (`/rest/2.0/outputModule/export/json`); the inventory shape stays the same.
- Operating-model IDs differ per tenant: the client resolves types, roles and statuses by name, so custom
  asset type names appear as "Unmapped" rather than failing. Map them in step 5.

## Related skills
- Step 1 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-migrate` (next step), `migration-reconcile` (after apply).
- Demo only (customers skip; their Collibra and Snowflake already hold the data and metadata):
  ```bash
  "$PY" "[ROOT]/scripts/upload_raw_to_s3.py" --profile <aws_profile>   # land raw parquet in S3
  "$PY" "[ROOT]/scripts/sf.py" "[ROOT]/sql/01_demo_setup.sql"           # S3 -> STAGING -> CURATED -> views, no governance
  "$PY" "[ROOT]/scripts/seed_collibra_demo.py" --dry-run                # then without --dry-run; --teardown removes the community
  ```
