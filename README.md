# collibra-to-horizon-context

A migration kit that moves Collibra catalog and governance metadata into Snowflake Horizon Context. It exports a Collibra community, generates reviewable SQL from a single mapping file, and applies that SQL in gated steps. It then pushes external lineage over OpenLineage and reconciles the result against the export.

The kit migrates:

- tags
- descriptions
- ownership
- contacts
- classification
- masking and row access policies
- reference data
- semantic views
- Business Glossary terms
- data quality rules (as Data Metric Functions)
- data product listings
- lineage, including column level

Business Glossary and Horizon Context are preview features. Confirm enablement with your Snowflake account team.

## Documentation

- [docs/MIGRATION_GUIDE.md](docs/MIGRATION_GUIDE.md): approach, architecture, mapping reference, runbook, findings, verification queries
- [docs/CAPABILITY_MAP.md](docs/CAPABILITY_MAP.md): 21 Collibra capabilities mapped to Horizon, with fit ratings
- [config/mapping.example.yaml](config/mapping.example.yaml): mapping template with every decision explained
- [demo/POWER_BI.md](demo/POWER_BI.md): Power BI report and Horizon connector setup for the demo
- [Architecture diagram (Lucidchart)](https://lucid.app/lucidchart/74662339-83d9-4c75-8be7-02b653d0b413/view)

## Quick start

1. **Install the plugin.** The GitHub repository is private and requires access; you can also install from a local checkout.
   ```bash
   cortex plugin install https://github.com/sfc-gh-palapaty/collibra-to-horizon-context
   # or: cortex plugin install <local dir>
   pip install -r requirements.txt
   ```
2. **Store credentials.** They never go in the repository.
   ```bash
   # Collibra password (or set COLLIBRA_PASSWORD)
   security add-generic-password -U -a <collibra_user> -s collibra-snowflake -w
   # Snowflake PAT for lineage: Keychain service snowflake-pat-collibra-mig
   ```
3. **Run the migration.**
   ```bash
   python3 scripts/collibra_export.py --community "<YOUR_COMMUNITY_NAME>"   # discover
   cp config/mapping.example.yaml config/mapping.yaml                      # design: edit placeholders
   python3 scripts/generate_sql.py                                         # build generated/APPLY_*.sql
   python3 scripts/apply_migration.py                                      # dry run
   python3 scripts/apply_migration.py --apply                              # apply ungated steps
   python3 scripts/push_openlineage.py --dry-run                           # lineage preview
   python3 scripts/push_openlineage.py                                     # push external lineage
   python3 scripts/reconcile.py                                            # verify
   ```

In Cortex Code, the same flow is available as these skills:

- `$collibra-assess`
- `$collibra-migrate`
- `$collibra-glossary`
- `$collibra-protect`
- `$collibra-quality`
- `$collibra-products`
- `$collibra-lineage`
- `$migration-reconcile`

## Repository layout

| Path | Contents |
|---|---|
| `config/` | `mapping.yaml` (demo), `mapping.example.yaml` (customer template) |
| `scripts/` | `collibra_export.py`, `generate_sql.py`, `apply_migration.py`, `push_openlineage.py`, `reconcile.py`, Collibra/Snowflake clients; demo-only `seed_collibra_demo.py`, `upload_raw_to_s3.py` |
| `generated/` | `APPLY_*.sql` produced by `generate_sql.py` (review before applying) |
| `exports/` | `inventory.json`, `assessment.md` produced by the export |
| `sql/` | `01_demo_setup.sql`: demo pipeline objects without governance metadata |
| `demo/` | `collibra_seed.yaml` (demo Collibra content), `POWER_BI.md` |
| `skills/` | Cortex Code skills |
| `docs/` | Migration guide and capability map |

## Safety

- **Dry run by default.** `apply_migration.py` and `push_openlineage.py --dry-run` print what they would do. Nothing changes until you pass `--apply`, or run `push_openlineage.py` without `--dry-run`.
- **Gated steps.** Higher-impact changes each need their own flag:

  | Flag | Effect | Why it is gated |
  |---|---|---|
  | `--with-policies` | Applies masking and row access policies | Takes effect for every query |
  | `--approve-glossary` | Approves glossary terms | By FQN only; the kit never approves the account-wide queue |
  | `--with-listing` | Publishes the data product listing | |

- **Scoped runs.** `--only 02,03` applies selected files only.
- **Read-only export.** The export only reads from Collibra. Only the demo seeder writes to Collibra.
- **No secrets in the repo.** Credentials come from the macOS Keychain or environment variables.

## Teardown (demo)

```bash
python3 scripts/push_openlineage.py --delete       # remove external lineage edges pushed by the kit
python3 scripts/seed_collibra_demo.py --teardown   # delete the demo Collibra community
```

```sql
DROP LISTING IF EXISTS ORDER_METRICS;
DROP SHARE IF EXISTS SH_ORDER_METRICS;
DROP SCHEMA IF EXISTS DEMO.COLLIBRA_MIGRATION_DEMO;
DROP SCHEMA IF EXISTS DEMO.COLLIBRA_GOVERNANCE;
DROP ROLE IF EXISTS COLLIBRA_MIG_ANALYST;
DROP ROLE IF EXISTS COLLIBRA_MIG_GOVERNANCE;
DROP ROLE IF EXISTS COLLIBRA_MIG_ADMIN;
```

Customer environments: tear down only the objects your mapping created, and check each one before you drop it.
