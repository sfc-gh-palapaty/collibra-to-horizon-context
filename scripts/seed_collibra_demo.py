"""Seed Collibra with the demo S3 -> Snowflake -> Power BI flow and its governance metadata.

DEMO ONLY. Customers skip this script: their Collibra already holds the metadata.

Uses Collibra core REST 2.0 (not the async Import API) so each step is synchronous and debuggable.
Idempotent: assets are matched by (name, domain). Attributes, tags and relations are written
with PUT (replace per type), so re-running converges instead of duplicating.

Run:
    python3 scripts/seed_collibra_demo.py --dry-run
    python3 scripts/seed_collibra_demo.py
    python3 scripts/seed_collibra_demo.py --teardown      # deletes the whole demo community
"""
from __future__ import annotations

import argparse
import pathlib
import sys
from collections import defaultdict

import yaml

from collibra_client import Collibra, CollibraError, chunked

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = ROOT / "demo" / "collibra_seed.yaml"


class Seeder:
    def __init__(self, c: Collibra, spec: dict, dry_run: bool):
        self.c, self.spec, self.dry = c, spec, dry_run
        self.domains: dict[str, dict] = {}
        self.assets: dict[str, dict] = {}        # logical key -> asset
        self.pending_assets: list[tuple[str, str, str, str, str | None]] = []
        self.attrs: dict[tuple[str, str], list] = defaultdict(list)   # (asset key, attr type) -> values
        self.rels: dict[tuple[str, str, str], list[str]] = defaultdict(list)  # (src key, role, tgt type) -> tgt keys
        self.tags: dict[str, list[str]] = {}
        self.statuses: dict[str, str] = {}
        self.resp: list[tuple[str, str, str]] = []   # (asset key, role name, owner ref)
        self.stats: dict[str, int] = defaultdict(int)
        sf = spec["snowflake"]
        self.sf_prefix = f"{sf['database']}.{sf['schema']}"

    # ------------------------------------------------------------ plan helpers
    def asset(self, key: str, name: str, type_name: str, domain: str, display: str | None = None) -> str:
        self.pending_assets.append((key, name, type_name, domain, display))
        return key

    def attr(self, key: str, attr_type: str, value) -> None:
        if value is None or value == "":
            return
        self.attrs[(key, attr_type)].append(value)

    def rel(self, src: str, role: str, tgt: str) -> None:
        self.rels[(src, role, self._type_of(tgt))].append(tgt)

    def _type_of(self, key: str) -> str:
        for k, _, t, _, _ in self.pending_assets:
            if k == key:
                return t
        raise KeyError(f"relation target {key} not planned")

    def _planned(self, key: str) -> bool:
        return any(k == key for k, *_ in self.pending_assets)

    def col_key(self, ref: str) -> str:
        return f"col:{ref}"

    def obj_key(self, name: str) -> str:
        return f"obj:{name}"

    # ------------------------------------------------------------ build plan from spec
    def plan(self) -> None:
        s = self.spec
        # S3
        s3 = s["s3"]
        fs = self.asset("s3:fs", s3["file_system"]["name"], "S3 File System", "s3")
        b = self.asset("s3:bucket", s3["bucket"]["name"], "S3 Bucket", "s3")
        d = self.asset("s3:dir", s3["directory"]["name"], "Directory", "s3")
        f = self.asset("s3:file", s3["file"]["name"], "File", "s3", s3["file"]["display"])
        for k, src in [(fs, s3["file_system"]), (b, s3["bucket"]), (d, s3["directory"]), (f, s3["file"])]:
            for a, v in (src.get("attrs") or {}).items():
                self.attr(k, a, v)
        self.tags[f] = s3["file"].get("tags", [])
        self.rel(fs, "contains", b)
        self.rel(b, "contains", d)
        self.rel(d, "contains", f)
        for fld in s3["fields"]:
            fk = self.asset(f"s3:field:{fld}", f"{s3['file']['name']}#{fld}", "Field", "snowflake", fld)
            self.rel(f, "contains", fk)

        # Snowflake
        sf = s["snowflake"]
        db = self.asset("sf:db", sf["database"], "Database", "snowflake")
        sch = self.asset("sf:schema", self.sf_prefix, "Schema", "snowflake", sf["schema"])
        self.rel(db, "has", sch)
        for oname, o in sf["objects"].items():
            ok = self.asset(self.obj_key(oname), f"{self.sf_prefix}.{oname}", o["type"], "snowflake", oname)
            self.rel(ok, "is part of", sch)
            self.attr(ok, "Description", o.get("description"))
            if o.get("certified") and o["type"] == "Table":
                self.attr(ok, "Certified", True)
            if o.get("status"):
                self.statuses[ok] = o["status"]
            self.tags[ok] = o.get("tags", [])
            for role_key, role_name in [("owner", "Owner"), ("steward", "Data Steward"), ("custodian", "Data Custodian")]:
                if o.get(role_key):
                    self.resp.append((ok, role_name, s["people"][o[role_key]]))
            for pos, (cname, col) in enumerate(o["columns"].items(), start=1):
                ck = self.asset(self.col_key(f"{oname}.{cname}"), f"{self.sf_prefix}.{oname}.{cname}", "Column",
                                "snowflake", cname)
                self.rel(ck, "is part of", ok)
                self.attr(ck, "Description", col.get("description"))
                self.attr(ck, "Technical Data Type", col.get("type"))
                self.attr(ck, "Column Position", pos)
                if col.get("pk"):
                    self.attr(ck, "Is Primary Key", True)
                if col.get("pii"):
                    self.attr(ck, "Personally Identifiable Information", True)
                if col.get("security"):
                    self.attr(ck, "Security Classification", col["security"])

        # Power BI
        pbi = s["powerbi"]
        ws = self.asset("pbi:ws", pbi["workspace"]["name"], "Power BI Workspace", "powerbi")
        dm = self.asset("powerbi.data_model", pbi["data_model"]["name"], "Power BI Data Model", "powerbi")
        rp = self.asset("powerbi.report", pbi["report"]["name"], "Power BI Report", "powerbi")
        for k, src in [(ws, pbi["workspace"]), (dm, pbi["data_model"]), (rp, pbi["report"])]:
            self.attr(k, "Description", src.get("description"))
            if src.get("certified"):
                self.attr(k, "Certified", True)
        self.tags[rp] = ["domain:revenue", "data_zone:consumption"]

        # Lineage: column level where mapped, object level always
        for job in s["lineage"]:
            src_k = "s3:file" if job["from"] == "s3" else (job["from"] if job["from"].startswith("powerbi.") else self.obj_key(job["from"]))
            tgt_k = job["to"] if job["to"].startswith("powerbi.") else self.obj_key(job["to"])
            src_t, tgt_t = self._type_of(src_k), self._type_of(tgt_k)
            if src_t == "File":
                pass  # file -> table is carried by field -> column edges (no File->Table lineage type in Collibra)
            elif src_t == "Table" and tgt_t == "Table":
                self.rel(src_k, "sources", tgt_k)
            else:
                self.rel(src_k, "is source for", tgt_k)
            for scol, tcols in (job.get("columns") or {}).items():
                sck = f"s3:field:{scol}" if job["from"] == "s3" else self.col_key(f"{job['from']}.{scol}")
                for tcol in tcols:
                    tck = self.col_key(f"{job['to']}.{tcol}")
                    self.rel(sck, "targets" if job["from"] == "s3" else "sources", tck)

        # Data categories (privacy)
        for dc in s["data_categories"]:
            k = self.asset(f"dc:{dc['name']}", dc["name"], "Data Category", "privacy")
            self.attr(k, "Definition", dc["definition"])
        for oname, o in sf["objects"].items():
            for cname, col in o["columns"].items():
                if col.get("category"):
                    self.rel(self.col_key(f"{oname}.{cname}"), "is categorized by", f"dc:{col['category']}")
        for cat in s3["file"].get("data_categories", []):
            self.rel("s3:file", "contains", f"dc:{cat}")

        # Reference data
        for cs in s["code_sets"]:
            csk = self.asset(f"cs:{cs['name']}", cs["name"], "Code Set", "codes")
            self.attr(csk, "Description", cs["description"])
            for v in cs["values"]:
                vk = self.asset(f"cv:{cs['name']}:{v['code']}", f"{cs['name']}:{v['code']}", "Code Value", "codes", v["code"])
                self.attr(vk, "Description", v.get("description"))
                self.attr(vk, "Descriptive Example", v.get("example"))
                self.rel(vk, "is part of", csk)
            for ref in cs.get("applies_to", []):
                self.rel(self.col_key(ref), "allowed value set", csk)

        # Glossary
        terms = {t["name"] for t in s["glossary"]}
        for t in s["glossary"]:
            tk = self.asset(f"bt:{t['name']}", t["name"], "Business Term", "glossary")
            self.attr(tk, "Definition", t["definition"])
            self.attr(tk, "Descriptive Example", t.get("example"))
            self.statuses[tk] = t.get("status", "Candidate")
            for syn in t.get("synonyms", []):
                sk = self.asset(f"bt:{syn}", syn, "Business Term", "glossary")
                self.attr(sk, "Definition", f"Synonym of {t['name']}.")
                self.statuses[sk] = "Accepted"
                self.rel(tk, "synonym", sk)
            for ref in t.get("represents", []):
                self.rel(tk, "represents", self.col_key(ref))
        for t in s["glossary"]:
            for g in t.get("groups", []):
                if g in terms:
                    self.rel(f"bt:{t['name']}", "groups", f"bt:{g}")
            if t.get("codes"):
                cs = next(c for c in s["code_sets"] if c["name"] == t["codes"])
                for v in cs["values"]:
                    self.rel(f"bt:{t['name']}", "has code", f"cv:{cs['name']}:{v['code']}")

        for kpi in s["kpis"]:
            kk = self.asset(f"kpi:{kpi['name']}", kpi["name"], "KPI", "glossary")
            self.attr(kk, "Description", kpi["description"])
            self.attr(kk, "Calculation Rule", kpi["calculation"])
            self.attr(kk, "Sql", kpi["sql"])
            self.statuses[kk] = "Accepted"
            for ref in kpi.get("calculated_using", []):
                self.rel(kk, "is calculated using", self.col_key(ref))
            if kpi.get("model"):
                self.rel(kk, "has model", self.obj_key(kpi["model"]))
            if kpi.get("term"):
                self.rel(kk, "synonym", f"bt:{kpi['term']}")

        for bd in s["business_dimensions"]:
            bk = self.asset(f"bd:{bd['name']}", bd["name"], "Business Dimension", "business")
            self.attr(bk, "Description", bd["description"])
            for ref in bd.get("represents", []):
                self.rel(bk, "represents", self.col_key(ref))
            if bd.get("codes"):
                self.rel(bk, "represents", f"cs:{bd['codes']}")

        # Data quality
        for r in s["dq_rules"]:
            rk = self.asset(f"dq:{r['name']}", r["name"], "Data Quality Rule", "rulebook")
            self.attr(rk, "Description", f"{r['dimension']} check on {r['column']}")
            self.attr(rk, "Predicate", r["predicate"])
            self.attr(rk, "Rule Type", "Custom Rule")          # Collibra DQ engine rule kind (multi-value picklist)
            self.attr(rk, "Finding Type", r["dimension"])       # DQ dimension: Completeness, Uniqueness, ...
            self.attr(rk, "Rule Status", "Passing" if r["passing"] * 100 >= r["threshold"] else "Breaking")
            self.attr(rk, "Business Criticality", "High")
            self.attr(rk, "Threshold", r["threshold"])
            self.attr(rk, "Frequency", "Daily")
            col_ref = self.col_key(r["column"])
            self.rel(rk, "governs", col_ref if self._planned(col_ref) else self.obj_key(r["column"].split(".")[0]))
            mk = self.asset(f"dqm:{r['name']}", f"{r['name']} - latest result", "Data Quality Metric", "rulebook")
            self.attr(mk, "Passing Fraction", r["passing"])
            self.attr(mk, "Loaded Rows", r["rows"])
            self.attr(mk, "Rows Passed", int(r["rows"] * r["passing"]))
            self.attr(mk, "Rows Failed", r["rows"] - int(r["rows"] * r["passing"]))
            self.attr(mk, "Threshold", r["threshold"])
            self.attr(mk, "Result", r["passing"] * 100 >= r["threshold"])
            self.rel(rk, "executed by", mk)

        for dc in s["data_contracts"]:
            ck = self.asset(f"contract:{dc['name']}", dc["name"], "Data Contract", "products")
            self.attr(ck, "Description", dc["description"])
            for a, v in dc.get("attrs", {}).items():
                self.attr(ck, a, v)
            for o in dc.get("governs", []):
                self.rel(self.obj_key(o), "governed by", ck)
            for rn in dc.get("rules", []):
                self.rel(ck, "groups", f"dq:{rn}")

        for dp in s["data_products"]:
            pk = self.asset(f"dp:{dp['name']}", dp["name"], "Data Product", "products")
            self.attr(pk, "Description", dp["description"])
            for a, v in dp.get("attrs", {}).items():
                self.attr(pk, a, v)
            self.statuses[pk] = dp.get("status", "Candidate")
            for o in dp.get("represents", []):
                self.rel(pk, "represents", self.obj_key(o))
            for t in dp.get("terms", []):
                self.rel(pk, "relates to", f"bt:{t}")
            self.resp.append((pk, "Owner", s["people"][dp["owner"]]))
            self.resp.append((pk, "Data Steward", s["people"][dp["steward"]]))

        # Policies / standards / regulations
        for p in s["policies"]:
            pk = self.asset(f"pol:{p['name']}", p["name"], "Policy", "policies")
            self.attr(pk, "Description", p["description"])
            self.attr(pk, "Scope", p["scope"])
            self.resp.append((pk, "Owner", s["people"]["privacy"]))
            for ref in p["applies_to"]:
                tgt = self.col_key(ref) if "." in ref else self.obj_key(ref)
                self.rel(tgt, "governed by", pk)
        for st in s["standards"]:
            sk = self.asset(f"std:{st['name']}", st["name"], "Standard", "policies")
            self.attr(sk, "Description", st["description"])
            self.rel(sk, "is included in", f"pol:{st['policy']}")
        for rg in s["regulations"]:
            rk = self.asset(f"reg:{rg['name']}", rg["name"], "Regulation", "regs")
            self.attr(rk, "Description", rg["description"])
            for ref in rg["regulates"]:
                self.rel(rk, "regulates", self.col_key(ref))

        # AI governance
        for uc in s["ai_use_cases"]:
            uk = self.asset(f"ai:{uc['name']}", uc["name"], "AI Use Case", "business")
            self.attr(uk, "Description", uc["description"])
            for a, v in uc.get("attrs", {}).items():
                self.attr(uk, a, v)
            for o in uc.get("represents", []):
                self.rel(uk, "represents", self.obj_key(o))
            for t in uc.get("terms", []):
                self.rel(uk, "refers to", f"bt:{t}")

    # ------------------------------------------------------------ apply
    def apply(self) -> None:
        c, s = self.c, self.spec
        comm = c.find_community(s["community"]["name"])
        if self.dry:
            print(f"[dry-run] community '{s['community']['name']}' {'exists' if comm else 'would be created'}")
        elif not comm:
            comm = c.post("/communities", {"name": s["community"]["name"], "description": s["community"]["description"]})
            self.stats["communities"] += 1

        # Community-level stewardship first: asset-creation workflows (e.g. Data Product
        # onboarding) need a Business Steward candidate or the bulk create is rejected.
        if comm and not self.dry:
            for role_name, owner_ref in s["community"].get("responsibilities", {}).items():
                self._ensure_resp(comm["id"], "Community", role_name, owner_ref)

        for key, d in s["domains"].items():
            dt = c.domain_types[d["type"]]
            dom = c.find_domain(d["name"], comm["id"]) if comm else None
            if not dom and not self.dry:
                dom = c.post("/domains", {"name": d["name"], "communityId": comm["id"], "typeId": dt["id"]})
                self.stats["domains"] += 1
            self.domains[key] = dom or {"id": f"<new:{d['name']}>"}

        # assets
        to_create = []
        for key, name, tname, dkey, display in self.pending_assets:
            dom = self.domains[dkey]
            existing = c.find_asset(name, dom["id"]) if not str(dom["id"]).startswith("<new") else None
            if existing:
                self.assets[key] = existing
            else:
                to_create.append((key, {"name": name, "displayName": display or name, "domainId": dom["id"],
                                        "typeId": c.asset_types[tname]["id"]}))
        print(f"assets: {len(self.pending_assets)} planned, {len(to_create)} new")
        if self.dry:
            self._print_plan()
            return

        # Batch per asset type; a type-specific workflow failure must not block the rest.
        by_type: dict[str, list] = defaultdict(list)
        for key, body in to_create:
            by_type[body["typeId"]].append((key, body))
        for batch_all in by_type.values():
            for batch in chunked(batch_all, 100):
                try:
                    created = c.post("/assets/bulk", [b for _, b in batch])
                    for (key, _), a in zip(batch, created):
                        self.assets[key] = a
                    self.stats["assets"] += len(created)
                except CollibraError as e:
                    print(f"  bulk create failed ({str(e)[:140]}); retrying one by one")
                    for key, body in batch:
                        try:
                            self.assets[key] = c.post("/assets", body)
                            self.stats["assets"] += 1
                        except CollibraError as e2:
                            print(f"  FAIL asset {body['name']}: {str(e2)[:200]}")
        missing = [k for k, *_ in self.pending_assets if k not in self.assets]
        if missing:
            print(f"  {len(missing)} assets not created; relations/attributes on them are skipped: {missing}")
            self.pending_assets = [p for p in self.pending_assets if p[0] in self.assets]
            self.attrs = defaultdict(list, {k: v for k, v in self.attrs.items() if k[0] in self.assets})
            self.tags = {k: v for k, v in self.tags.items() if k in self.assets}
            self.statuses = {k: v for k, v in self.statuses.items() if k in self.assets}
            self.resp = [r for r in self.resp if r[0] in self.assets]
            self.rels = defaultdict(list, {k: [t for t in v if t in self.assets] for k, v in self.rels.items()
                                           if k[0] in self.assets})

        # statuses
        for key, st in self.statuses.items():
            c.request("PATCH", f"/assets/{self.assets[key]['id']}", {"statusId": c.statuses[st]["id"]})

        # attributes (replace per type)
        for (key, aname), values in self.attrs.items():
            at = c.attribute_types.get(aname)
            if not at:
                print(f"  WARN attribute type not found: {aname}")
                continue
            try:
                c.request("PUT", f"/assets/{self.assets[key]['id']}/attributes", {"typeId": at["id"], "values": values})
                self.stats["attributes"] += len(values)
            except CollibraError as e:
                print(f"  WARN attribute {aname} on {key}: {str(e)[:160]}")

        # tags
        for key, tags in self.tags.items():
            if tags:
                c.request("PUT", f"/assets/{self.assets[key]['id']}/tags", {"tagNames": tags})
                self.stats["tags"] += len(tags)

        # relations (replace per type + direction)
        grouped: dict[tuple[str, str, bool], list[str]] = defaultdict(list)
        for (src, role, ttype), tgts in self.rels.items():
            stype = self._type_of(src)
            try:
                rt, rev = c.relation_type(stype, role, ttype)
            except CollibraError as e:
                print(f"  WARN {e}")
                continue
            for t in tgts:
                grouped[(src, rt["id"], rev)].append(t)
        for (src, rtid, rev), tgts in grouped.items():
            ids = sorted({self.assets[t]["id"] for t in tgts})
            body = {"typeId": rtid, "relatedAssetIds": ids, "relationDirection": "TO_SOURCE" if rev else "TO_TARGET"}
            try:
                c.request("PUT", f"/assets/{self.assets[src]['id']}/relations", body)
                self.stats["relations"] += len(ids)
            except CollibraError as e:
                print(f"  WARN relation from {src}: {str(e)[:200]}")

        # responsibilities
        for key, role_name, owner_ref in self.resp:
            self._ensure_resp(self.assets[key]["id"], "Asset", role_name, owner_ref)

        print("seeded:", dict(self.stats))
        print(f"community id: {comm['id']}")

    def _ensure_resp(self, resource_id: str, resource_type: str, role_name: str, owner_ref: str) -> None:
        c = self.c
        kind, ident = owner_ref.split(":", 1)
        owner_id = c.find_user(ident)["id"] if kind == "user" else self._group_id(ident)
        role_id = c.roles[role_name]["id"]
        existing = c.get("/responsibilities", resourceIds=resource_id, roleIds=role_id, ownerIds=owner_id,
                         includeInherited="false")["results"]
        if not existing:
            c.post("/responsibilities", {"roleId": role_id, "ownerId": owner_id, "resourceId": resource_id,
                                         "resourceType": resource_type})
            self.stats["responsibilities"] += 1

    def _group_id(self, name: str) -> str:
        res = self.c.get("/userGroups", name=name)["results"]
        match = [g for g in res if g["name"] == name]
        if not match:
            raise CollibraError(f"user group not found: {name}")
        return match[0]["id"]

    def _print_plan(self) -> None:
        by_type: dict[str, int] = defaultdict(int)
        for _, _, t, _, _ in self.pending_assets:
            by_type[t] += 1
        print("  assets by type:", dict(by_type))
        print("  attribute values:", sum(len(v) for v in self.attrs.values()))
        print("  relations:", sum(len(v) for v in self.rels.values()))
        print("  tagged assets:", sum(1 for v in self.tags.values() if v))
        print("  responsibilities:", len(self.resp))
        missing = set()
        for (src, role, ttype) in self.rels:
            try:
                self.c.relation_type(self._type_of(src), role, ttype)
            except CollibraError as e:
                missing.add(str(e))
        for m in sorted(missing):
            print("  MISSING", m)


def teardown(c: Collibra, name: str) -> None:
    comm = c.find_community(name)
    if not comm:
        print("nothing to delete")
        return
    c.request("DELETE", f"/communities/{comm['id']}")
    print(f"deleted community {name} ({comm['id']})")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="https://snowflake.collibra.com")
    ap.add_argument("--user", default="phani")
    ap.add_argument("--keychain-service", default="collibra-snowflake")
    ap.add_argument("--spec", default=str(SPEC))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--teardown", action="store_true")
    args = ap.parse_args()

    spec = yaml.safe_load(open(args.spec))
    c = Collibra(args.base_url, args.user, args.keychain_service)
    if args.teardown:
        teardown(c, spec["community"]["name"])
        return
    s = Seeder(c, spec, args.dry_run)
    s.plan()
    s.apply()


if __name__ == "__main__":
    sys.exit(main())
