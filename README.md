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

1. **Install the plugin** and its Python dependencies. The GitHub repository is private and requires access;
   you can also install from a local checkout or an unzipped copy (`cortex plugin install <dir>`).
   ```bash
   cortex plugin install https://github.com/sfc-gh-palapaty/collibra-to-horizon-context
   KIT=~/.snowflake/cortex/plugins/collibra-to-horizon
   python3 -m pip install -r "$KIT/requirements.txt"      # or inside a virtualenv
   ```
   Update later with `cortex plugin uninstall collibra-to-horizon` then the same install command
   (`--force` does not reinstall a GitHub-sourced plugin).
2. **Create a working directory.** Your config and outputs live here, never inside the plugin
   (the scripts refuse to write there, because updates replace it). Override with `COLLIBRA_KIT_WORK`.
   ```bash
   mkdir -p ~/collibra-migration/{config,exports,generated} && cd ~/collibra-migration
   cp "$KIT/config/mapping.example.yaml" config/mapping.yaml   # fill in the placeholders
   ```
3. **Store credentials.** They never go in the repository.
   ```bash
   # Collibra password (or set COLLIBRA_PASSWORD)
   security add-generic-password -U -a <collibra_user> -s collibra-snowflake -w
   # Snowflake PAT for lineage (or set SNOWFLAKE_PAT); -a/-s must match lineage.pat_keychain_* in mapping.yaml
   security add-generic-password -U -a <snowflake_user> -s snowflake-pat-collibra-mig -w
   ```
4. **Run the migration** from the working directory.
   ```bash
   python3 "$KIT/scripts/collibra_export.py" --base-url https://<tenant>.collibra.com --user <collibra_user> \
     --community "<YOUR_COMMUNITY_NAME>"                       # discover -> exports/
   python3 "$KIT/scripts/generate_sql.py"                      # build generated/APPLY_*.sql
   python3 "$KIT/scripts/apply_migration.py"                   # dry run
   python3 "$KIT/scripts/apply_migration.py" --apply           # apply ungated steps (01-10)
   python3 "$KIT/scripts/push_openlineage.py" --dry-run        # lineage preview
   python3 "$KIT/scripts/push_openlineage.py"                  # push external lineage
   python3 "$KIT/scripts/reconcile.py"                         # verify -> exports/reconcile_report.md
   ```

In Cortex Code, start from your working directory with `/collibra-start` (or `$collibra-start`). It shows
progress, then loads each skill below in order. You confirm before every step and sign it off before the
next one starts. Stop at any point; running it again resumes at the first unfinished step
(`python3 "$KIT/scripts/migration_status.py"` shows the same table). The step skills, namespaced by the plugin:

- `collibra-to-horizon:collibra-start` (start here)
- `collibra-to-horizon:collibra-assess`
- `collibra-to-horizon:collibra-migrate`
- `collibra-to-horizon:collibra-glossary`
- `collibra-to-horizon:collibra-protect`
- `collibra-to-horizon:collibra-quality`
- `collibra-to-horizon:collibra-products`
- `collibra-to-horizon:collibra-lineage`
- `collibra-to-horizon:migration-reconcile`

Verified on Cortex Code 1.1.91: installed from GitHub, all 8 skills discovered in a new session, and the full
flow (export, 13 apply steps, lineage push, reconcile 23/23) run from a clean working directory.

**Presenting the demo?** `python3 "$KIT/scripts/demo_reset.py" --apply` removes everything the kit applied
but keeps the demo tables, views and their native lineage, so the migration can be shown again from the start.
It is a dry run without `--apply` and never touches Collibra. See [`docs/FIELD_DEMO.md`](docs/FIELD_DEMO.md).

## Repository layout

| Path | Contents |
|---|---|
| `config/` | `mapping.yaml` (demo), `mapping.example.yaml` (customer template) |
| `scripts/` | `collibra_export.py`, `generate_sql.py`, `apply_migration.py`, `push_openlineage.py`, `reconcile.py`, `migration_status.py`, Collibra/Snowflake clients; demo-only `seed_collibra_demo.py`, `upload_raw_to_s3.py`, `demo_reset.py` |
| `generated/` | `APPLY_*.sql` produced by `generate_sql.py` (review before applying) |
| `exports/` | `inventory.json`, `assessment.md` produced by the export |
| `sql/` | `01_demo_setup.sql`: demo pipeline objects without governance metadata |
| `demo/` | `collibra_seed.yaml` (demo Collibra content), `POWER_BI.md` |
| `skills/` | Cortex Code skills (`collibra-start` orchestrates the other eight) |
| `commands/` | `/collibra-start` slash command |
| `docs/` | Migration guide, capability map, field demo runbook (`FIELD_DEMO.md`) |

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
