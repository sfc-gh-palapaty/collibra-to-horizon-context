"""Apply generated/APPLY_NN_*.sql to Snowflake, one statement at a time, with an audit trail.

Dry run by default (prints the plan). Steps 11-13 change access or publish data and need explicit flags.

    python3 scripts/apply_migration.py                                   # dry run, steps 01-10
    python3 scripts/apply_migration.py --apply                           # steps 01-10
    python3 scripts/apply_migration.py --apply --with-policies --approve-glossary --with-listing
    python3 scripts/apply_migration.py --apply --only 02 03              # selected steps

SYSTEM$ glossary functions report failure inside a JSON envelope instead of raising; those are checked.
"Already exists" outcomes count as success so re-runs are safe. Results: exports/apply_results.json.
"""
from __future__ import annotations

import argparse
import io
import json
import pathlib
import re
import sys
import time

from snowflake.connector.util_text import split_statements

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from sf import ROOT, connect  # noqa: E402
import glossary_util  # noqa: E402

GATED = {"11": "--with-policies", "12": "--approve-glossary", "13": "--with-listing"}
ALREADY = re.compile(r"already exists|already (approved|associated|has)|duplicate|is already", re.I)
NOT_FOUND = re.compile(r"(no term|term not) found", re.I)


def statements(path: pathlib.Path) -> list[str]:
    out = []
    for stmt, _ in split_statements(io.StringIO(path.read_text()), remove_comments=True):
        s = stmt.strip().rstrip(";").strip()
        if s:
            out.append(s)
    return out


def envelope_error(value) -> str | None:
    """Return an error message if a SYSTEM$ result is a JSON error envelope."""
    if not isinstance(value, str) or not value.lstrip().startswith("{"):
        return None
    try:
        doc = json.loads(value)
    except ValueError:
        return None
    if isinstance(doc, dict) and doc.get("error"):
        return doc.get("message") or doc.get("errorMessage") or json.dumps(doc)[:300]
    return None


DRAFT_ASSET = re.compile(r"SYSTEM\$DRAFT_GLOSSARY_ASSET\('((?:[^']|'')*)', \$\$(.*?)\$\$", re.S)


def existing_drafts(cur, s: str, cache: dict) -> bool:
    """True when a DRAFT_GLOSSARY_ASSET statement would duplicate a pending suggestion (that call is not idempotent)."""
    m = DRAFT_ASSET.search(s)
    if not m:
        return False
    ref_term = m.group(1).replace("''", "'")
    domain, _, term = ref_term.partition(".")
    if domain not in cache:
        cache[domain] = glossary_util.pending_associations(cur, domain)
    return (term, glossary_util.asset_key(json.loads(m.group(2)))) in cache[domain]


def run_step(con, path: pathlib.Path, retired: list[str]) -> dict:
    res = {"file": path.name, "ok": 0, "already": 0, "failed": 0, "errors": []}
    cur = con.cursor()
    pending: dict = {}
    for s in statements(path):
        gone = any(f"'{t}'" in s for t in retired)
        if existing_drafts(cur, s, pending):
            res["already"] += 1
            continue
        try:
            cur.execute(s)
            row = cur.fetchone() if cur.description else None
            err = envelope_error(row[0]) if row else None
            if err and (ALREADY.search(err) or (gone and NOT_FOUND.search(err))):
                res["already"] += 1
            elif err:
                res["failed"] += 1
                res["errors"].append({"sql": s[:400], "error": err})
            else:
                res["ok"] += 1
        except Exception as e:  # noqa: BLE001 - record and keep going; each statement is independent
            msg = str(e)
            if ALREADY.search(msg):
                res["already"] += 1
            else:
                res["failed"] += 1
                res["errors"].append({"sql": s[:400], "error": msg[:500]})
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="execute (default is a dry run)")
    ap.add_argument("--with-policies", action="store_true", help="step 11: masking and row access policies")
    ap.add_argument("--approve-glossary", action="store_true", help="step 12: approve migrated terms by FQN")
    ap.add_argument("--with-listing", action="store_true", help="step 13: share + organization listing")
    ap.add_argument("--only", nargs="*", help="step numbers, e.g. 02 03 or 02,03")
    ap.add_argument("--mapping", help="accepted for symmetry with the other scripts; SQL is already generated")
    ap.add_argument("--dir", default=str(ROOT / "generated"))
    ap.add_argument("--connection")
    ap.add_argument("-v", "--verbose", action="store_true", help="dry run: print every statement")
    args = ap.parse_args()
    if args.only:
        args.only = [p.zfill(2) for o in args.only for p in o.split(",") if p]

    enabled = {"11": args.with_policies, "12": args.approve_glossary, "13": args.with_listing}
    files = sorted(pathlib.Path(args.dir).glob("APPLY_*.sql"))
    if not files:
        sys.exit(f"no APPLY_*.sql in {args.dir}; run scripts/generate_sql.py first")
    plan = []
    for f in files:
        num = f.name.split("_")[1]
        if args.only and num not in args.only:
            continue
        if num in GATED and not enabled[num]:
            print(f"skip {f.name:34s} (needs {GATED[num]})")
            continue
        plan.append(f)

    if not args.apply:
        for f in plan:
            print(f"plan {f.name:34s} {len(statements(f)):4d} statements")
            if args.verbose:
                for s in statements(f):
                    print("   ", s.replace("\n", " ")[:200])
        print("dry run: add --apply to execute")
        return

    results = []
    rf = pathlib.Path(args.dir) / "retired_terms.json"
    retired = json.loads(rf.read_text()) if rf.exists() else []
    with connect(args.connection) as con:
        con.cursor().execute("USE ROLE ACCOUNTADMIN")
        for f in plan:
            t0 = time.time()
            r = run_step(con, f, retired)
            r["seconds"] = round(time.time() - t0, 1)
            results.append(r)
            print(f"{f.name:34s} ok={r['ok']:3d} already={r['already']:2d} failed={r['failed']:2d} ({r['seconds']}s)")
            for e in r["errors"]:
                print(f"   ERROR {e['error'][:220]}\n         {e['sql'][:160]}")
    out = ROOT / "exports" / "apply_results.json"
    out.parent.mkdir(exist_ok=True)
    # merge with earlier runs so partial --only runs build one audit file (latest run per step wins)
    prior = json.loads(out.read_text()).get("steps", []) if out.exists() else []
    merged = {r["file"]: r for r in prior}
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    for r in results:
        merged[r["file"]] = {**r, "applied_at": stamp}
    out.write_text(json.dumps({"steps": [merged[k] for k in sorted(merged)]}, indent=2))
    failed = sum(r["failed"] for r in results)
    print(f"results -> {out} ({failed} failed statements)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
