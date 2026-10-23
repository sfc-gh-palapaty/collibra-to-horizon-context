"""Glossary helpers shared by apply_migration.py and cleanup: draft-association de-duplication.

SYSTEM$DRAFT_GLOSSARY_ASSET is not idempotent: each call queues another pending suggestion. These helpers
scope every lookup to one glossary domain so they never touch other teams' drafts.
"""
from __future__ import annotations

import json


def _sys(cur, sql: str) -> dict:
    cur.execute(sql)
    doc = json.loads(cur.fetchone()[0])
    if doc.get("error"):
        raise RuntimeError(doc.get("message") or doc)
    return doc


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def domain_draft_terms(cur, domain: str) -> dict[str, str]:
    """termId -> term name for DRAFT terms in the domain."""
    return {t["termId"]: t["name"] for t in _sys(cur, f"SELECT SYSTEM$GET_GLOSSARY_TERM_DRAFTS({_lit(domain)})")["terms"]
            if t.get("domain") == domain}


def asset_key(ref: dict) -> tuple:
    return (ref.get("refType", "").upper(), (ref.get("fqn") or "").upper(),
            (ref.get("dimensionName") or ref.get("objectName") or ref.get("subObjectName") or "").upper())


def pending_associations(cur, domain: str) -> dict[tuple, list[str]]:
    """(term name, asset key) -> [associationDraftId, ...] for pending drafts on this domain's draft terms."""
    terms = domain_draft_terms(cur, domain)
    out: dict[tuple, list[str]] = {}
    for d in _sys(cur, "SELECT SYSTEM$GET_GLOSSARY_ASSOCIATION_DRAFTS()")["associationDrafts"]:
        if d["termId"] in terms and d.get("status") == "DRAFT":
            out.setdefault((terms[d["termId"]], asset_key(d)), []).append(d["associationDraftId"])
    return out


def dedupe(cur, domain: str) -> int:
    """Delete all but one pending draft per (term, asset). Returns number deleted."""
    n = 0
    for ids in pending_associations(cur, domain).values():
        for i in sorted(ids)[1:]:
            _sys(cur, f"SELECT SYSTEM$DELETE_GLOSSARY_ASSOCIATION_DRAFT({_lit(i)})")
            n += 1
    return n


if __name__ == "__main__":
    import argparse
    import pathlib
    import sys

    import yaml

    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from sf import ROOT, connect

    ap = argparse.ArgumentParser(description="Remove duplicate pending glossary association drafts")
    ap.add_argument("--mapping", default=str(ROOT / "config" / "mapping.yaml"))
    ap.add_argument("--connection")
    args = ap.parse_args()
    dom = yaml.safe_load(open(args.mapping))["glossary"]["domain"]
    with connect(args.connection) as con:
        print(f"deleted {dedupe(con.cursor(), dom)} duplicate association drafts in '{dom}'")
