"""Reconcile Collibra (exports/inventory.json) against what is live in Snowflake Horizon.

Expected values come from the same logic that generated the SQL (generate_sql.Generator), so a mismatch means
an apply step did not land or something drifted afterwards. Also runs a functional policy test as the analyst role.

    python3 scripts/reconcile.py                   # -> exports/reconcile.json + exports/reconcile_report.md
    python3 scripts/reconcile.py --mapping config/mapping.yaml --skip-functional
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from collections import defaultdict

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from generate_sql import Generator  # noqa: E402
from sf import EXPORTS, GENERATED, MAPPING, connect, query, writable  # noqa: E402


def sys_json(con, sql: str) -> dict:
    cur = con.cursor()
    cur.execute(sql)
    doc = json.loads(cur.fetchone()[0])
    if doc.get("error"):
        raise RuntimeError(doc.get("message") or doc)
    return doc


class Reconciler:
    def __init__(self, con, gen: Generator, mapping: dict, generated: pathlib.Path):
        self.con, self.g, self.m = con, gen, mapping
        self.gen_sql = {p.name: p.read_text() for p in generated.glob("APPLY_*.sql")}
        self.rows: list[dict] = []
        self.details: dict[str, list] = defaultdict(list)
        self.db = mapping["snowflake"]["database"]

    def add(self, row: int | str, capability: str, expected: int, actual: int, note: str = "") -> None:
        status = "PASS" if actual == expected else ("PARTIAL" if actual else "FAIL")
        self.rows.append({"row": row, "capability": capability, "collibra": expected, "snowflake": actual,
                          "status": status, "note": note})

    def count_sql(self, file_prefix: str, pattern: str) -> int:
        sql = next(v for k, v in self.gen_sql.items() if k.startswith(file_prefix))
        return len(re.findall(pattern, sql))

    # ------------------------------------------------------------------ checks
    def tags(self) -> None:
        expected = self.g.tag_assignments()
        actual: set[tuple[str, str, str, str]] = set()  # (object, column, tag, value)
        for o in self.g.objects:
            fqn = self.g.fqn(o)
            for r in query(self.con, f"SELECT * FROM TABLE({self.db}.INFORMATION_SCHEMA.TAG_REFERENCES(%s, 'table'))", (fqn,)):
                actual.add((fqn, "", f"{r['TAG_DATABASE']}.{r['TAG_SCHEMA']}.{r['TAG_NAME']}", r["TAG_VALUE"]))
            for r in query(self.con, f"SELECT * FROM TABLE({self.db}.INFORMATION_SCHEMA.TAG_REFERENCES_ALL_COLUMNS(%s, 'table'))", (fqn,)):
                if r["LEVEL"] == "COLUMN":
                    actual.add((fqn, r["COLUMN_NAME"], f"{r['TAG_DATABASE']}.{r['TAG_SCHEMA']}.{r['TAG_NAME']}", r["TAG_VALUE"]))
        want = set()
        for aid, tags in expected.items():
            a = self.g.inv.assets[aid]
            if aid in self.g.col_parent:
                key = (self.g.fqn(self.g.col_parent[aid]), self.g.col_name(a))
            else:
                key = (self.g.fqn(a), "")
            for t, v in tags.items():
                want.add((*key, t.upper(), v))
        hit = want & actual
        self.details["tags_missing"] = sorted(map(list, want - actual))
        self.add(1, "Tags, attributes, domains, statuses -> object tags", len(want), len(hit))

    def comments(self) -> None:
        d = self.m["descriptions"]
        want, got = 0, 0
        for o in self.g.objects:
            db, sch, name = self.g.fqn(o).split(".")
            obj_c = query(self.con, f"SELECT COMMENT FROM {db}.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                          (sch, name))
            desc = self.g.inv.attr(o, d["object_attribute"])
            if desc:
                want += 1
                got += bool(obj_c and obj_c[0]["COMMENT"] == d["prefix"] + desc)
            cols = {r["COLUMN_NAME"]: r["COMMENT"] for r in query(
                self.con, f"SELECT COLUMN_NAME, COMMENT FROM {db}.INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                (sch, name))}
            for c in self.g.columns[o["id"]]:
                cd = self.g.inv.attr(c, d["column_attribute"])
                if cd:
                    want += 1
                    ok = cols.get(self.g.col_name(c)) == d["prefix"] + cd
                    got += ok
                    if not ok:
                        self.details["comments_mismatch"].append(f"{name}.{self.g.col_name(c)}")
        self.add(2, "Descriptions -> comments", want, got)

    def ownership(self) -> None:
        want, got = 0, 0
        for o in self.g.objects:
            who = self.g.inv.owner(o, "Owner", self.m["owners"].get("prefer", "direct"))
            role = self.m["owners"]["roles"].get(who)
            if not role:
                continue
            want += 1
            db, sch, name = self.g.fqn(o).split(".")
            r = query(self.con, f"SELECT TABLE_OWNER FROM {db}.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",
                      (sch, name))
            got += bool(r and r[0]["TABLE_OWNER"] == role)
        self.add(3, "Owner responsibility -> role ownership", want, got)

    def contacts(self) -> None:
        c_m = self.m["contacts"]
        want, got = 0, 0
        for o in self.g.objects:
            have = {r["PURPOSE"] for r in query(
                self.con, "SELECT PURPOSE FROM TABLE(SNOWFLAKE.CORE.GET_CONTACTS(%s, %s))", (self.g.fqn(o), self.g.kind(o)))}
            for crole, purpose in c_m["purposes"].items():
                who = self.g.inv.owner(o, crole, self.m["owners"].get("prefer", "direct"))
                if who and who in c_m["people"]:
                    want += 1
                    got += purpose in have
        self.add(4, "Stewardship responsibilities -> contacts", want, got)

    def classification(self) -> None:
        want, got = 0, 0
        for dc in self.g.inv.by_type["Data Category"]:
            privacy = self.m["classification"]["data_category_map"].get(dc["name"])
            for col in self.g.inv.out(dc, "categorizes", "Column"):
                if col["id"] not in self.g.col_parent or not privacy:
                    continue
                want += 1
                parent = self.g.fqn(self.g.col_parent[col["id"]])
                v = query(self.con, "SELECT SYSTEM$GET_TAG('SNOWFLAKE.CORE.PRIVACY_CATEGORY', %s, 'COLUMN') V",
                          (f"{parent}.{self.g.col_name(col)}",))
                got += bool(v and v[0]["V"] == privacy)
        self.add(5, "Data Categories -> PRIVACY_CATEGORY", want, got)

    def reference_data(self) -> None:
        want, got = 0, 0
        for cs in self.g.inv.by_type["Code Set"]:
            t = f"{self.db}.{self.m['snowflake']['schema']}.{self.m['reference_data']['table_prefix']}{re.sub(r'[^A-Za-z0-9_]', '_', cs['name']).upper()}"
            n = len(self.g.inv.inn(cs, "is part of", "Code Value"))
            want += n
            try:
                got += query(self.con, f"SELECT COUNT(*) N FROM {t}")[0]["N"]
            except Exception:  # noqa: BLE001
                self.details["reference_missing"].append(t)
        self.add(6, "Code Sets -> reference tables (code values)", want, got)

    def semantic_view(self) -> None:
        _, _, _, dims, facts, metrics = self.g.semantic_view_parts()
        rows = query(self.con, f"DESCRIBE SEMANTIC VIEW {self.g.sv_name()}")
        kinds = defaultdict(set)
        for r in rows:
            kinds[r["object_kind"]].add(r["object_name"])
        self.add(7, "KPIs -> semantic view metrics", len(metrics), len(kinds.get("METRIC", ())))
        self.add(7, "Business Dimensions/Terms -> semantic view dimensions", len(dims), len(kinds.get("DIMENSION", ())))

    def glossary(self) -> None:
        dom = self.m["glossary"]["domain"]
        q = dom.replace("'", "''")
        approved = {t["name"] for t in sys_json(self.con, f"SELECT SYSTEM$GET_GLOSSARY_TERM_LIST('{q}')")["terms"]}
        drafts = {t["name"] for t in sys_json(self.con, f"SELECT SYSTEM$GET_GLOSSARY_TERM_DRAFTS('{q}')")["terms"]}
        assets = self.g.glossary_assets()
        exp_appr = {a["name"] for a in assets if self.g.action(a) == "approve"}
        exp_draft = {a["name"] for a in assets if self.g.action(a) == "draft"}
        exp_ret = {a["name"] for a in assets if self.g.action(a) == "retire"}
        self.details["glossary_not_approved"] = sorted(exp_appr - approved)
        self.details["glossary_not_draft"] = sorted(exp_draft - drafts)
        self.add(8, "Accepted terms/KPIs -> approved glossary terms", len(exp_appr), len(exp_appr & approved))
        self.add(8, "Candidate assets -> draft glossary terms (steward queue)", len(exp_draft), len(exp_draft & drafts))
        self.add(8, "Obsolete terms -> retired", len(exp_ret), len(exp_ret - approved - drafts))
        graph = sys_json(self.con, f"SELECT SYSTEM$GET_GLOSSARY_GRAPH('{q}')")
        self.add(9, "Term relations -> glossary relationships",
                 self.count_sql("APPLY_12", r"CREATE_GLOSSARY_RELATIONSHIP\("), len(graph.get("relationships", [])))
        active = 0
        for name in sorted(approved & exp_appr):
            ref = f"{dom}.{name}".replace("'", "''")
            active += len(sys_json(self.con, f"SELECT SYSTEM$GET_GLOSSARY_TERM_ASSETS('{ref}')").get("assets", []))
        ids = {t["termId"] for t in sys_json(self.con, f"SELECT SYSTEM$GET_GLOSSARY_TERM_DRAFTS('{q}')")["terms"]}
        pend = [d for d in sys_json(self.con, "SELECT SYSTEM$GET_GLOSSARY_ASSOCIATION_DRAFTS()")["associationDrafts"]
                if d["termId"] in ids]
        self.add(10, "Term 'represents' -> active asset associations",
                 self.count_sql("APPLY_12", r"CREATE_GLOSSARY_ASSOCIATION\("), active)
        self.add(10, "Candidate term 'represents' -> draft associations",
                 self.count_sql("APPLY_12", r"DRAFT_GLOSSARY_ASSET\("), len(pend))

    def data_quality(self) -> None:
        got, suspended = 0, []
        for o in self.g.objects:
            for r in query(self.con, f"SELECT * FROM TABLE({self.db}.INFORMATION_SCHEMA.DATA_METRIC_FUNCTION_REFERENCES("
                                     f"REF_ENTITY_NAME => %s, REF_ENTITY_DOMAIN => %s))", (self.g.fqn(o), self.g.kind(o).lower())):
                # attached but SUSPENDED_* never runs (e.g. the table owner lacks USAGE on a custom DMF)
                if r["SCHEDULE_STATUS"] == "STARTED":
                    got += 1
                else:
                    suspended.append(f"{self.g.fqn(o)}: {r['METRIC_NAME']} {r['SCHEDULE_STATUS']}")
        self.details["dq_not_started"] += suspended
        self.add(11, "DQ rules -> DMFs with expectations (schedule started)",
                 self.count_sql("APPLY_10", r"ADD DATA METRIC FUNCTION"), got,
                 f"{len(suspended)} not started" if suspended else "")

    def policies(self) -> None:
        refs = []
        for o in self.g.objects:
            refs += query(self.con, f"SELECT POLICY_KIND, POLICY_NAME, TAG_NAME, REF_COLUMN_NAME FROM TABLE({self.db}.INFORMATION_SCHEMA.POLICY_REFERENCES("
                                    f"REF_ENTITY_NAME => %s, REF_ENTITY_DOMAIN => %s))", (self.g.fqn(o), self.g.kind(o).lower()))
        pii_cols = sum(1 for aid, tags in self.g.tag_assignments().items()
                       for t in tags if t.endswith(".CONTAINS_PII") and aid in self.g.col_parent)
        masked = sum(1 for r in refs if r["POLICY_KIND"] == "MASKING_POLICY")
        rap = sum(1 for r in refs if r["POLICY_KIND"] == "ROW_ACCESS_POLICY")
        self.add(12, "Protect masking -> tag-based masking (PII columns)", pii_cols, masked)
        self.add(12, "Protect row filter -> row access policy",
                 self.count_sql("APPLY_11", r"ADD ROW ACCESS POLICY"), rap)

    def functional(self) -> None:
        sch = self.m["snowflake"]["schema"]
        rp = self.m["policies"]["row_access"][0]
        analyst = rp["entitlements"][0]["role"]
        allowed = {e["region"] for e in rp["entitlements"] if e["role"] == analyst}
        mask = self.m["policies"]["masking"][0]["mask_value"]
        cur = self.con.cursor()
        try:
            cur.execute("USE SECONDARY ROLES NONE")
            cur.execute(f"USE ROLE {analyst}")
            r = query(self.con, f"SELECT ARRAY_AGG(DISTINCT REGION) R, COUNT_IF(CUSTOMER_EMAIL <> %s) UNMASKED, COUNT(*) N "
                                f"FROM {self.db}.{sch}.CURATED_ORDERS", (mask,))[0]
            regions = set(json.loads(r["R"]))
            self.add(12, f"Functional: {analyst} sees only {sorted(allowed)}", 1, int(regions <= allowed and r["N"] > 0),
                     f"regions={sorted(regions)} rows={r['N']}")
            self.add(12, f"Functional: {analyst} sees masked PII", 1, int(r["UNMASKED"] == 0),
                     f"unmasked emails={r['UNMASKED']}")
        finally:
            cur.execute("USE ROLE ACCOUNTADMIN")
            cur.execute("USE SECONDARY ROLES ALL")

    def lineage(self) -> None:
        sch = self.m["snowflake"]["schema"]
        ev = json.loads(self.lineage_file.read_text())["events"] \
            if self.lineage_file.exists() else []
        exp_cols = sum(len(o["facets"].get("columnLineage", {}).get("fields", {})) for e in ev for o in e["outputs"])
        anchors = {e["outputs"][0]["name"] for e in ev if e["outputs"][0]["namespace"].startswith("snowflake://")} | \
                  {e["inputs"][0]["name"] for e in ev if e["inputs"][0]["namespace"].startswith("snowflake://")}
        external = set()
        for a in sorted(anchors):
            for direction in ("UPSTREAM", "DOWNSTREAM"):
                for r in query(self.con, "SELECT SOURCE_OBJECT_DOMAIN, SOURCE_OBJECT_NAME, TARGET_OBJECT_DOMAIN, TARGET_OBJECT_NAME "
                                         "FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(%s, 'TABLE', %s, 3))", (a, direction)):
                    if "EXTERNAL" in (r["SOURCE_OBJECT_DOMAIN"], r["TARGET_OBJECT_DOMAIN"]):
                        external.add((r["SOURCE_OBJECT_NAME"], r["TARGET_OBJECT_NAME"]))
        self.add(15, "Cross-platform lineage (OpenLineage, object edges)", len(ev), len(external))
        col_hits = 0
        for o in self.g.objects:
            for c in self.g.columns[o["id"]]:
                rows = query(self.con, "SELECT SOURCE_OBJECT_DOMAIN FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(%s, 'COLUMN', 'UPSTREAM', 1))",
                             (f"{self.g.fqn(o)}.{self.g.col_name(c)}",))
                col_hits += any(r["SOURCE_OBJECT_DOMAIN"] == "EXTERNAL_COLUMN" for r in rows)
        self.add(15, "Cross-platform column lineage (S3 field -> column)", exp_cols, col_hits)
        native = query(self.con, "SELECT COUNT(*) N FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(%s, 'TABLE', 'UPSTREAM', 5)) "
                                 "WHERE SOURCE_OBJECT_DOMAIN IN ('TABLE','VIEW')", (f"{self.db}.{sch}.V_ORDER_METRICS_GOVERNED",))
        skipped = len(json.loads(self.lineage_file.read_text()).get("skipped", [])) if ev else 0
        self.add(15, "Snowflake-internal hops (native ACCESS_HISTORY)", skipped, native[0]["N"])

    def listing(self) -> None:
        dp = self.m["data_products"]["listing"]
        rows = query(self.con, f"SHOW LISTINGS LIKE '{dp['listing']}'")
        self.add(16, "Data Product -> organization listing", 1 if dp.get("enabled") else 0, len(rows),
                 rows[0].get("state", "") if rows else "")

    def run(self, functional: bool) -> None:
        checks = [self.tags, self.comments, self.ownership, self.contacts, self.classification, self.reference_data,
                  self.semantic_view, self.glossary, self.data_quality, self.policies, self.lineage, self.listing]
        if functional:
            checks.insert(-2, self.functional)
        for c in checks:
            try:
                c()
            except Exception as e:  # noqa: BLE001 - one broken check must not hide the rest
                self.rows.append({"row": "-", "capability": c.__name__, "collibra": "?", "snowflake": "?",
                                  "status": "ERROR", "note": str(e)[:200]})


def markdown(rows: list[dict]) -> str:
    out = ["| Row | Capability | Collibra | Snowflake | Status | Note |", "|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['row']} | {r['capability']} | {r['collibra']} | {r['snowflake']} | {r['status']} | {r['note']} |")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mapping", default=str(MAPPING))
    ap.add_argument("--inventory", default=str(EXPORTS / "inventory.json"))
    ap.add_argument("--generated", default=str(GENERATED))
    ap.add_argument("--connection")
    ap.add_argument("--skip-functional", action="store_true", help="skip the role-switch policy test")
    args = ap.parse_args()

    mapping = yaml.safe_load(open(args.mapping))
    gen = Generator(json.loads(pathlib.Path(args.inventory).read_text()), mapping)
    with connect(args.connection) as con:
        con.cursor().execute("USE ROLE ACCOUNTADMIN")
        con.cursor().execute(f"USE WAREHOUSE {mapping['snowflake'].get('warehouse', 'COMPUTE_WH')}")
        rec = Reconciler(con, gen, mapping, pathlib.Path(args.generated))
        rec.lineage_file = pathlib.Path(args.inventory).resolve().parent / "lineage_events.json"
        rec.run(not args.skip_functional)
    exports = writable(pathlib.Path(args.inventory).resolve().parent)
    (exports / "reconcile.json").write_text(json.dumps({"rows": rec.rows, "details": rec.details}, indent=2, default=str))
    md = markdown(rec.rows)
    (exports / "reconcile_report.md").write_text(md)
    print(md)
    for k, v in rec.details.items():
        if v:
            print(f"{k}: {v[:10]}")
    bad = [r for r in rec.rows if r["status"] != "PASS"]
    print(f"{len(rec.rows) - len(bad)}/{len(rec.rows)} checks pass -> {exports / 'reconcile_report.md'}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
