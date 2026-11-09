#!/bin/bash
# Smoke-test the CLI forms the docs and skills use (no Snowflake writes: dry runs and --help only).
cd "$(dirname "$0")/.." || exit 1
PY=.venv/bin/python
run() { echo "## $*"; $PY -W ignore "$@" 2>&1 | tail -3 | cut -c1-140; }
run scripts/generate_sql.py --mapping config/mapping.yaml --inventory exports/inventory.json --out generated/
run scripts/apply_migration.py --mapping config/mapping.yaml --only 01,02,03,04,05
run scripts/apply_migration.py --mapping config/mapping.yaml --only 13 --with-listing
run scripts/apply_migration.py --only 02,03 -v
run scripts/push_openlineage.py --mapping config/mapping.yaml --dry-run
run scripts/reconcile.py --help
run scripts/collibra_export.py --help
run scripts/seed_collibra_demo.py --help
run scripts/glossary_util.py --help
run scripts/demo_reset.py --help
