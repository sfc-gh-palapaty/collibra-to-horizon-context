#!/bin/bash
# End-to-end customer test against the INSTALLED plugin, from a fresh working directory.
# Follows the skills in order: assess -> migrate -> glossary -> protect -> quality -> products -> lineage -> reconcile.
ROOT="$HOME/.snowflake/cortex/plugins/collibra-to-horizon"
WORK=/tmp/coco-customer
PY="$WORK/.venv/bin/python"          # customer's python3 with plugin requirements.txt installed
REPO_MAPPING="/Users/palapaty/Documents/Horizon Context/collibra-to-horizon-context/config/mapping.yaml"

# fresh workspace (keep the venv)
find "$WORK" -mindepth 1 -maxdepth 1 ! -name .venv ! -name '*.sh' ! -name '*.py' -exec rm -rf {} +
cd "$WORK" || exit 1
fail=0
step() {
  echo; echo "### [$1] ${*:2}" | sed "s#$ROOT#[ROOT]#g"
  "$PY" -W ignore "${@:2}" > step.log 2>&1; rc=$?
  grep -v -E "^\s*$" step.log | tail -${TAIL:-4} | cut -c1-170
  echo "exit=$rc"; [ $rc -eq 0 ] || fail=$((fail+1))
}

# collibra-assess
mkdir -p config exports generated
cp "$ROOT/config/mapping.example.yaml" config/mapping.yaml
step assess "$ROOT/scripts/collibra_export.py" --base-url https://snowflake.collibra.com --user phani \
  --keychain-service collibra-snowflake --community "Horizon Migration Demo" --out "$WORK/exports"
cp "$REPO_MAPPING" config/mapping.yaml     # stand-in for the customer's filled-in mapping decisions

# collibra-migrate
step migrate "$ROOT/scripts/generate_sql.py" --mapping config/mapping.yaml --inventory exports/inventory.json --out generated/
step migrate "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 01,02,03,04,05
TAIL=7 step migrate "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 01,02,03,04,05 --apply
# collibra-glossary
TAIL=5 step glossary "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 07,08,09 --apply
TAIL=3 step glossary "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 12 --apply --approve-glossary
# collibra-protect
TAIL=3 step protect "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 06 --apply
TAIL=3 step protect "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 11 --apply --with-policies
# collibra-quality
TAIL=3 step quality "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 10 --apply
# collibra-products
TAIL=3 step products "$ROOT/scripts/apply_migration.py" --mapping config/mapping.yaml --only 13 --apply --with-listing
# collibra-lineage
step lineage "$ROOT/scripts/push_openlineage.py" --mapping config/mapping.yaml --dry-run
TAIL=5 step lineage "$ROOT/scripts/push_openlineage.py" --mapping config/mapping.yaml
# migration-reconcile
TAIL=3 step reconcile "$ROOT/scripts/reconcile.py" --mapping config/mapping.yaml

echo; echo "### guard: running from inside the plugin dir must refuse to write"
(cd "$ROOT" && "$PY" -W ignore scripts/generate_sql.py --inventory "$WORK/exports/inventory.json" --mapping "$WORK/config/mapping.yaml" 2>&1 | tail -1 | cut -c1-170)
echo; echo "### plugin dir untouched (git-tracked files only, no exports/generated):"
ls "$ROOT"
echo; echo "### WORK outputs:"; ls "$WORK/exports"
echo; echo "FAILED STEPS: $fail"
