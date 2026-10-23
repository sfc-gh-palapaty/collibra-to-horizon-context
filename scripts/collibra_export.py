"""Export a Collibra community to a source-agnostic inventory + fit/gap assessment.

Outputs:
    exports/inventory.json   assets (attributes, tags, status, responsibilities) + relations
    exports/assessment.md    per-capability counts and Horizon fit (customer discovery artifact)

The inventory shape is catalog-neutral so the same generator can serve Alation/Atlan/DataHub exporters.
For very large communities, swap the per-asset calls for the Collibra Output Module
(/rest/2.0/outputModule/export/json); the inventory shape stays the same.

Run:
    python3 scripts/collibra_export.py --community "Horizon Migration Demo"
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from collibra_client import Collibra

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXPORTS = ROOT / "exports"

# Collibra asset type (or ancestor) -> capability row in docs/CAPABILITY_MAP.md
CAPABILITY = [
    ("Column", 2, "Descriptions / column metadata"),
    ("Table", 2, "Descriptions / table metadata"),
    ("Field", 15, "Lineage (external file fields)"),
    ("File", 15, "Lineage (external files)"),
    ("Storage Container", 15, "Lineage (external storage)"),
    ("File Storage", 15, "Lineage (external storage)"),
    ("Schema", 5, "Domain / hierarchy"),
    ("Database", 5, "Domain / hierarchy"),
    ("BI Data Model", 15, "BI lineage (Horizon connector)"),
    ("Report", 15, "BI lineage (Horizon connector)"),
    ("Power BI Workspace", 15, "BI lineage (Horizon connector)"),
    ("Data Category", 10, "Classification"),
    ("KPI", 8, "Metrics -> semantic view + glossary METRIC"),
    ("Business Dimension", 8, "Dimensions -> semantic view + glossary"),
    ("Business Term", 6, "Business glossary"),
    ("Code Value", 9, "Reference data"),
    ("Code Set", 9, "Reference data"),
    ("Data Quality Rule", 12, "Data quality -> DMFs"),
    ("Data Quality Metric", 12, "Data quality results"),
    ("Data Contract", 13, "Data contracts"),
    ("Data Product", 14, "Data products -> internal listings"),
    ("Standard", 18, "Policies / standards"),
    ("Regulation", 18, "Regulations"),
    ("Policy", 11, "Protect policies -> masking / row access"),
    ("AI Use Case", 17, "AI governance"),
]

FIT = {2: "Full", 5: "Partial", 6: "Full (PrPr)", 8: "Full", 9: "Partial", 10: "Full", 11: "Full",
       12: "Partial", 13: "Partial", 14: "Partial", 15: "Full", 17: "Partial", 18: "Partial"}


def capability_for(type_chain: list[str]) -> tuple[int, str]:
    for t in type_chain:
        for name, row, label in CAPABILITY:
            if t == name:
                return row, label
    return 0, "Unmapped"


def export(c: Collibra, community: str, workers: int = 8) -> dict:
    comm = c.find_community(community)
    if not comm:
        raise SystemExit(f"community not found: {community}")
    domains = {d["id"]: d for d in c.paged("/domains", communityId=comm["id"])}
    raw_assets = c.assets_in_community(comm["id"])

    def detail(a: dict) -> dict:
        aid = a["id"]
        attrs: dict[str, list] = defaultdict(list)
        for at in c.paged("/attributes", assetId=aid):
            attrs[at["type"]["name"]].append(at["value"])
        tags = [t["name"] for t in (c.get(f"/assets/{aid}/tags") or [])]
        resp = c.paged("/responsibilities", resourceIds=aid, includeInherited="true")
        rels = c.paged("/relations", sourceId=aid)
        chain = c.ancestors(a["type"]["name"])
        dom = domains.get(a["domain"]["id"], a["domain"])
        return {
            "id": aid,
            "name": a["name"],
            "display_name": a.get("displayName") or a["name"],
            "type": a["type"]["name"],
            "type_chain": chain,
            "domain": dom["name"],
            "domain_type": dom.get("type", {}).get("name"),
            "status": a.get("status", {}).get("name"),
            "attributes": dict(attrs),
            "tags": tags,
            "responsibilities": [
                {"role": r["role"]["name"],
                 "owner_type": "group" if r["owner"].get("resourceType") == "UserGroup" else "user",
                 "owner_id": r["owner"]["id"],
                 "inherited": r.get("baseResource", {}).get("id") not in (None, aid)}
                for r in resp
            ],
            "_relations": [
                {"source_id": aid, "target_id": r["target"]["id"], "relation_type_id": r["type"]["id"]}
                for r in rels
            ],
        }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        assets = list(pool.map(detail, raw_assets))

    # resolve relation type names and owner names once
    rt_by_id = {rt["id"]: rt for rt in c.relation_types}
    owner_names: dict[str, str] = {}
    for a in assets:
        for r in a["responsibilities"]:
            if r["owner_id"] not in owner_names:
                path = "/userGroups/" if r["owner_type"] == "group" else "/users/"
                o = c.get(path + r["owner_id"])
                owner_names[r["owner_id"]] = o.get("name") or o.get("userName")
            r["owner_name"] = owner_names[r["owner_id"]]
    ids = {a["id"] for a in assets}
    relations = []
    for a in assets:
        for r in a.pop("_relations"):
            rt = rt_by_id[r["relation_type_id"]]
            relations.append({**r, "role": rt["role"], "co_role": rt["coRole"],
                              "def_source_type": rt["sourceType"]["name"], "def_target_type": rt["targetType"]["name"],
                              "target_in_scope": r["target_id"] in ids})

    return {
        "source": {"system": "collibra", "url": c.base.removesuffix("/rest/2.0"), "community": community,
                   "community_id": comm["id"], "exported_at": dt.datetime.now(dt.timezone.utc).isoformat()},
        "domains": [{"id": d["id"], "name": d["name"], "type": d.get("type", {}).get("name")} for d in domains.values()],
        "assets": sorted(assets, key=lambda x: (x["type"], x["name"])),
        "relations": relations,
    }


def assessment(inv: dict) -> str:
    rows: dict[int, Counter] = defaultdict(Counter)
    labels: dict[int, str] = {}
    unmapped = Counter()
    for a in inv["assets"]:
        row, label = capability_for(a["type_chain"])
        if row:
            rows[row][a["type"]] += 1
            labels[row] = label
        else:
            unmapped[a["type"]] += 1
    tag_count = sum(len(a["tags"]) for a in inv["assets"])
    direct = [r for a in inv["assets"] for r in a["responsibilities"] if not r["inherited"]]
    status = Counter(a["status"] for a in inv["assets"])
    rel_roles = Counter(r["role"] for r in inv["relations"])
    lineage_roles = {"sources", "targets", "is source for", "is target of", "source for"}
    lineage = sum(n for role, n in rel_roles.items() if role in lineage_roles)

    out = [
        f"# Collibra -> Horizon Context assessment: {inv['source']['community']}",
        "",
        f"Exported {inv['source']['exported_at']} from {inv['source']['url']}",
        f"{len(inv['assets'])} assets, {len(inv['relations'])} relations, {tag_count} tag assignments, "
        f"{len(direct)} direct responsibilities, {lineage} lineage relations.",
        "",
        "## By capability (rows refer to docs/CAPABILITY_MAP.md)",
        "",
        "| Row | Capability | Collibra asset types | Count | Horizon fit |",
        "|---|---|---|---|---|",
    ]
    for row in sorted(rows):
        types = ", ".join(f"{t} ({n})" for t, n in rows[row].most_common())
        out.append(f"| {row} | {labels[row]} | {types} | {sum(rows[row].values())} | {FIT.get(row, '-')} |")
    out += ["", "## Cross-cutting metadata", "",
            f"- Tags (row 1): {tag_count} assignments, distinct: "
            f"{', '.join(sorted({t for a in inv['assets'] for t in a['tags']}))}",
            f"- Responsibilities (rows 3-4): "
            f"{', '.join(f'{k} ({v})' for k, v in Counter(r['role'] for r in direct).most_common())}",
            f"- Statuses (row 7): {', '.join(f'{k} ({v})' for k, v in status.most_common())}",
            f"- Relation roles: {', '.join(f'{k} ({v})' for k, v in rel_roles.most_common())}",
            ""]
    if unmapped:
        out += ["## Unmapped asset types (need a mapping decision)", ""] + [f"- {t}: {n}" for t, n in unmapped.most_common()]
    out += ["", "## Not migrated (documented gaps)", "",
            "- Workflows (approval, onboarding, access request): redesign as glossary draft/approve, listing approvals, Tasks + Streamlit",
            "- Comments, ratings, conversations",
            "- Collibra DQ adaptive (ML) rules: re-create as explicit DMFs",
            "- Community/domain folder tree: flattened to tags + glossary domains",
            ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="https://snowflake.collibra.com")
    ap.add_argument("--user", default="phani")
    ap.add_argument("--keychain-service", default="collibra-snowflake")
    ap.add_argument("--community", default="Horizon Migration Demo")
    ap.add_argument("--out", default=str(EXPORTS))
    args = ap.parse_args()

    c = Collibra(args.base_url, args.user, args.keychain_service)
    inv = export(c, args.community)
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "inventory.json").write_text(json.dumps(inv, indent=1, default=str))
    (out / "assessment.md").write_text(assessment(inv))
    print(f"exported {len(inv['assets'])} assets, {len(inv['relations'])} relations -> {out}")


if __name__ == "__main__":
    main()
