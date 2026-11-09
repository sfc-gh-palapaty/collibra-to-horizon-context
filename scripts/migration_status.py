"""Where a Collibra -> Horizon migration stands, phase by phase, read from the files in WORK.

Drives the collibra-start skill: the first phase that is not done or skipped is the next one to run.
Only the standard library and paths.py are used, so this works before Snowflake or Collibra is set up.

    python3 scripts/migration_status.py                         # table + NEXT line
    python3 scripts/migration_status.py --json                  # same, machine readable
    python3 scripts/migration_status.py --mark assess done      # record the confirmed mapping.yaml
    python3 scripts/migration_status.py --mark products skipped --note "no internal listings"
    python3 scripts/migration_status.py --mark glossary pending # clear a mark

Progress marks live in exports/migration_progress.json. Everything else is derived from
exports/inventory.json, exports/apply_results.json, exports/lineage_push_results.json and exports/reconcile.json.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from paths import EXPORTS, GENERATED, MAPPING, WORK, writable  # noqa: E402

# (phase, skill, APPLY step numbers, what it covers). Order is the migration order.
PHASES = [
    ("assess", "collibra-assess", [], "Collibra export, assessment, confirmed mapping.yaml"),
    ("migrate", "collibra-migrate", ["01", "02", "03", "04", "05"], "SQL generation; schema, tags, comments, owners, contacts"),
    ("glossary", "collibra-glossary", ["07", "08", "09", "12"], "Reference data, semantic view, Business Glossary"),
    ("protect", "collibra-protect", ["06", "11"], "Classification, masking and row access policies"),
    ("quality", "collibra-quality", ["10"], "Data Metric Functions, expectations, data contracts"),
    ("products", "collibra-products", ["13"], "Data product tags, internal Marketplace listing"),
    ("lineage", "collibra-lineage", [], "External and column-level lineage via OpenLineage"),
    ("reconcile", "migration-reconcile", [], "PASS/FAIL report against the Collibra inventory"),
]
NAMES = [p[0] for p in PHASES]
PROGRESS = EXPORTS / "migration_progress.json"


def load(path: pathlib.Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def mtime(path: pathlib.Path) -> float:
    return path.stat().st_mtime if path.exists() else 0.0


def applied_steps() -> dict[str, dict]:
    steps = load(EXPORTS / "apply_results.json", {}).get("steps", [])
    return {s["file"].split("_")[1]: s for s in steps if s.get("file", "").startswith("APPLY_")}


def from_steps(nums: list[str], applied: dict[str, dict]) -> tuple[str, str]:
    done = [n for n in nums if n in applied]
    failed = [n for n in done if applied[n].get("failed")]
    if failed:
        return "failed", "failed statements in " + ", ".join(f"APPLY_{n}" for n in failed)
    if len(done) == len(nums):
        return "done", "applied " + ", ".join(nums)
    if done:
        return "partial", "applied " + ", ".join(done) + "; not yet " + ", ".join(n for n in nums if n not in done)
    return "pending", "not applied"


def evaluate() -> list[dict]:
    marks = load(PROGRESS, {}).get("phases", {})
    applied = applied_steps()
    generated = sorted(GENERATED.glob("APPLY_*.sql"))
    rows = []
    for name, skill, nums, covers in PHASES:
        mark = marks.get(name, {})
        if name == "assess":
            have = (EXPORTS / "inventory.json").exists() and (EXPORTS / "assessment.md").exists()
            if not have:
                state, note = "pending", "no exports/inventory.json or assessment.md"
            elif mark.get("state") != "done":
                state, note = "partial", "exported; mapping.yaml not confirmed"
            elif mtime(MAPPING) > mark.get("at_epoch", 0):
                state, note = "partial", "mapping.yaml changed since it was confirmed"
            else:
                state, note = "done", f"mapping.yaml confirmed {mark.get('at', '')}".strip()
        elif name == "lineage":
            results = load(EXPORTS / "lineage_push_results.json", None)
            if results is None:
                state, note = "pending", "no lineage push yet"
            else:
                bad = [r for r in results if not 200 <= int(r.get("status", 0)) < 300]
                state = "failed" if bad else "done"
                note = f"{len(results) - len(bad)}/{len(results)} events accepted"
        elif name == "reconcile":
            rec = EXPORTS / "reconcile.json"
            rows_ = load(rec, {}).get("rows", [])
            if not rows_:
                state, note = "pending", "not run"
            else:
                fails = [r for r in rows_ if r.get("status") != "PASS"]
                latest = max(mtime(EXPORTS / "apply_results.json"), mtime(EXPORTS / "lineage_push_results.json"))
                if fails:
                    state, note = "failed", f"{len(fails)} of {len(rows_)} checks not PASS"
                elif mtime(rec) < latest:
                    state, note = "partial", "stale: apply or lineage ran after the last reconcile"
                else:
                    state, note = "done", f"{len(rows_)}/{len(rows_)} PASS"
        else:
            state, note = from_steps(nums, applied)
            if name == "migrate":
                if not generated:
                    state, note = "pending", "no generated/APPLY_*.sql"
                elif mtime(MAPPING) > min(mtime(g) for g in generated):
                    note += "; mapping.yaml is newer than generated SQL, regenerate"
                    state = "partial" if state == "done" else state
        # a manual mark wins for skipped phases, and for done when the files cannot show it
        if mark.get("state") == "skipped":
            state, note = "skipped", mark.get("note") or "skipped by decision"
        elif mark.get("state") == "done" and name != "assess" and state in ("pending", "partial"):
            state, note = "done", mark.get("note") or "marked done"
        rows.append({"phase": name, "skill": skill, "steps": nums, "covers": covers, "state": state, "note": note})
    return rows


def mark(phase: str, state: str, note: str | None) -> None:
    doc = load(PROGRESS, {"phases": {}})
    phases = doc.setdefault("phases", {})
    if state == "pending":
        phases.pop(phase, None)
    else:
        phases[phase] = {"state": state, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "at_epoch": time.time()}
        if note:
            phases[phase]["note"] = note
    writable(PROGRESS).write_text(json.dumps(doc, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(description="Migration progress by phase")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    ap.add_argument("--mark", nargs=2, metavar=("PHASE", "STATE"), help=f"PHASE in {NAMES}; STATE done|skipped|pending")
    ap.add_argument("--note", help="reason stored with --mark (e.g. why a phase was skipped)")
    args = ap.parse_args()

    if args.mark:
        phase, state = args.mark
        if phase not in NAMES or state not in ("done", "skipped", "pending"):
            sys.exit(f"--mark PHASE STATE: PHASE in {NAMES}, STATE in done|skipped|pending")
        if phase == "assess" and state == "skipped":
            sys.exit("assess cannot be skipped: every later phase reads the confirmed mapping.yaml")
        mark(phase, state, args.note)

    rows = evaluate()
    nxt = next((r for r in rows if r["state"] not in ("done", "skipped")), None)
    if args.json:
        print(json.dumps({"work": str(WORK), "phases": rows, "next": nxt and nxt["phase"]}, indent=2))
        return
    print(f"work dir: {WORK}")
    for i, r in enumerate(rows, 1):
        steps = ",".join(r["steps"]) or "-"
        print(f"{i}. {r['phase']:10s} {r['state']:8s} {r['skill']:20s} [{steps}] {r['note']}")
    print(f"NEXT: {nxt['phase']} ({nxt['skill']})" if nxt else "NEXT: none, migration complete")


if __name__ == "__main__":
    main()
