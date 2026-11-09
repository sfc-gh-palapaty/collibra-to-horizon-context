"""Soft reset of the demo: remove everything the kit applied, keep the data objects from sql/01_demo_setup.sql.

Tables and views are not recreated, so data and native ACCESS_HISTORY lineage survive and the demo can be re-run
minutes later, showing real before/after. The plan is read from live Snowflake state, scoped to what mapping.yaml
names: the data schema, the governance schema, the glossary domain, the share and listing. Collibra is never touched.

    python3 scripts/demo_reset.py                       # dry run: print the plan, change nothing
    python3 scripts/demo_reset.py --apply               # execute, then archive exports/ and generated/
    python3 scripts/demo_reset.py --apply --keep-export # keep inventory.json + assessment.md (skip the live export)

Order: external lineage, listing, glossary, kit-created data objects, governance on the remaining tables and views
(policies, DMFs, tags, contacts, comments, ownership), then the governance schema. Run artifacts move to
archive/reset_<timestamp>/ so migration_status.py starts again at assess.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import shutil
import subprocess
import sys
import time

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from sf import EXPORTS, GENERATED, MAPPING, ROOT, WORK, connect, query, writable  # noqa: E402
import glossary_util  # noqa: E402

KEEP_WITH_EXPORT = ("inventory.json", "assessment.md")
# kit objects created in the data schema; everything else there came from 01_demo_setup.sql
KIT_CREATED = re.compile(r"CREATE (?:OR REPLACE )?(TABLE|SEMANTIC VIEW|VIEW) (?:IF NOT EXISTS )?([\w$]+\.[\w$]+\.[\w$]+)",
                         re.I)
# undo statements that find nothing to undo are fine on a partial or repeated reset
BENIGN = re.compile(r"does not exist|not found|no \w+ found|is not set|not attached|no such|has no", re.I)
# active glossary links the kit created (APPLY_12); a term cannot be deleted while it has any
ASSOC = re.compile(r"SYSTEM\$CREATE_GLOSSARY_ASSOCIATION\(('(?:[^']|'')*'), (\$\$.*?\$\$)", re.S)
REL = re.compile(r"SYSTEM\$CREATE_GLOSSARY_RELATIONSHIP\(('(?:[^']|'')*'), ('(?:[^']|'')*')")


def lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


class Plan:
    def __init__(self) -> None:
        self.steps: list[tuple[str, str]] = []  # (section, sql)

    def add(self, section: str, sql: str) -> None:
        self.steps.append((section, sql))


def sys_call(cur, sql: str) -> dict:
    cur.execute(sql)
    doc = json.loads(cur.fetchone()[0])
    if doc.get("error"):
        raise RuntimeError(doc.get("errorMessage") or doc.get("message") or json.dumps(doc)[:300])
    return doc


# ------------------------------------------------------------------ plan builders
def plan_listing(con, m: dict, plan: Plan) -> None:
    lst = (m.get("data_products") or {}).get("listing") or {}
    if not lst:
        return
    for r in query(con, f"SHOW LISTINGS LIKE {lit(lst['listing'])}"):
        if r["name"].upper() != lst["listing"].upper():
            continue
        if r.get("state", "").upper() == "PUBLISHED":
            plan.add("listing", f"ALTER LISTING {r['name']} UNPUBLISH")
        plan.add("listing", f"DROP LISTING IF EXISTS {r['name']}")
    if any(r["name"].split(".")[-1].upper() == lst["share"].upper() and r["kind"] == "OUTBOUND"
           for r in query(con, f"SHOW SHARES LIKE {lit(lst['share'])}")):
        plan.add("listing", f"DROP SHARE IF EXISTS {lst['share']}")


def plan_glossary(con, m: dict, plan: Plan, generated: pathlib.Path) -> None:
    dom = m["glossary"]["domain"]
    cur = con.cursor()
    try:
        approved = sys_call(cur, f"SELECT SYSTEM$GET_GLOSSARY_TERM_LIST({lit(dom)})")["terms"]
        drafts = sys_call(cur, f"SELECT SYSTEM$GET_GLOSSARY_TERM_DRAFTS({lit(dom)})")["terms"]
    except RuntimeError as e:
        if BENIGN.search(str(e)):
            return  # domain already gone
        raise
    for ids in glossary_util.pending_associations(cur, dom).values():
        for i in ids:
            plan.add("glossary", f"SELECT SYSTEM$DELETE_GLOSSARY_ASSOCIATION_DRAFT({lit(i)})")
    # live associations lose their asset reference once the object is dropped, so undo from the SQL that made them
    approve = sorted(generated.glob("APPLY_12_*.sql"))
    if approve:
        sql = approve[0].read_text()
        for term, ref in ASSOC.findall(sql):
            plan.add("glossary", f"SELECT SYSTEM$DELETE_GLOSSARY_ASSOCIATION({term}, {ref})")
        for src, tgt in REL.findall(sql):
            plan.add("glossary", f"SELECT SYSTEM$DELETE_GLOSSARY_RELATIONSHIP({src}, {tgt})")
    elif approved:
        print(f"note: no APPLY_12 in {generated}; approved terms with associations will not delete (pass --generated)")
    # scoped to this domain only; other teams' glossary content is never listed, so never deleted
    for t in sorted({t["name"] for t in approved + drafts if t.get("domain") == dom}):
        plan.add("glossary", f"SELECT SYSTEM$DELETE_GLOSSARY_TERM({lit(dom + '.' + t)})")
    plan.add("glossary", f"SELECT SYSTEM$DELETE_GLOSSARY_DOMAIN({lit(dom)})")


def kit_created(generated: pathlib.Path, db: str, schema: str) -> dict[str, str]:
    """FQN -> kind for objects the generated SQL creates in the data schema."""
    out = {}
    for f in sorted(generated.glob("APPLY_*.sql")):
        for kind, fqn in KIT_CREATED.findall(f.read_text()):
            if fqn.upper().startswith(f"{db}.{schema}.".upper()):
                out[fqn.upper()] = kind.upper()
    return out


def plan_data_objects(con, m: dict, plan: Plan, generated: pathlib.Path, owner_role: str) -> None:
    sf_m = m["snowflake"]
    db, schema, gov = sf_m["database"], sf_m["schema"], sf_m["governance_schema"]
    ours = (f"{db}.{gov}".upper(), "SNOWFLAKE.CORE")  # only these tag/policy schemas are removed
    created = kit_created(generated, db, schema)
    if not generated.exists():
        print(f"note: {generated} not found; kit-created reference tables and semantic view are not detected")
    for fqn, kind in sorted(created.items(), key=lambda kv: kv[1] != "SEMANTIC VIEW"):
        plan.add("kit objects", f"DROP {kind} IF EXISTS {fqn}")

    objs = query(con, f"SELECT table_name, table_type, table_owner, comment FROM {db}.INFORMATION_SCHEMA.TABLES "
                      f"WHERE table_schema = %s ORDER BY table_type, table_name", (schema.upper(),))
    for o in objs:
        fqn = f"{db}.{schema}.{o['TABLE_NAME']}".upper()
        if fqn in created:
            continue
        kind = "TABLE" if o["TABLE_TYPE"] == "BASE TABLE" else "VIEW"
        col_kw = "MODIFY COLUMN" if kind == "TABLE" else "ALTER COLUMN"
        sec = f"{kind.lower()} {o['TABLE_NAME']}"

        for p in query(con, f"SELECT * FROM TABLE({db}.INFORMATION_SCHEMA.POLICY_REFERENCES("
                            f"REF_ENTITY_NAME => %s, REF_ENTITY_DOMAIN => %s))", (fqn, kind.lower())):
            if f"{p['POLICY_DB']}.{p['POLICY_SCHEMA']}".upper() not in ours or p.get("TAG_NAME"):
                continue  # not ours, or tag-based (removed with the tag below)
            pfqn = f"{p['POLICY_DB']}.{p['POLICY_SCHEMA']}.{p['POLICY_NAME']}"
            pk = p["POLICY_KIND"]
            if pk == "ROW_ACCESS_POLICY":
                plan.add(sec, f"ALTER {kind} {fqn} DROP ROW ACCESS POLICY {pfqn}")
            elif pk == "AGGREGATION_POLICY":
                plan.add(sec, f"ALTER {kind} {fqn} UNSET AGGREGATION POLICY")
            elif pk in ("MASKING_POLICY", "PROJECTION_POLICY") and p.get("REF_COLUMN_NAME"):
                what = pk.split("_")[0]
                plan.add(sec, f"ALTER {kind} {fqn} {col_kw} {p['REF_COLUMN_NAME']} UNSET {what} POLICY")

        if kind == "TABLE":
            dmfs = query(con, f"SELECT * FROM TABLE({db}.INFORMATION_SCHEMA.DATA_METRIC_FUNCTION_REFERENCES("
                              f"REF_ENTITY_NAME => %s, REF_ENTITY_DOMAIN => 'TABLE'))", (fqn,))
            for d in dmfs:
                cols = ", ".join(a["name"] for a in json.loads(d["REF_ARGUMENTS"] or "[]"))
                plan.add(sec, f"ALTER TABLE {fqn} DROP DATA METRIC FUNCTION "
                              f"{d['METRIC_DATABASE_NAME']}.{d['METRIC_SCHEMA_NAME']}.{d['METRIC_NAME']} ON ({cols})")
            sched = query(con, f"SHOW PARAMETERS LIKE 'DATA_METRIC_SCHEDULE' IN TABLE {fqn}")
            if sched and sched[0].get("level"):  # empty level = inherited default, nothing to unset
                plan.add(sec, f"ALTER TABLE {fqn} UNSET DATA_METRIC_SCHEDULE")

        obj_tags, col_tags = [], {}
        for t in query(con, f"SELECT * FROM TABLE({db}.INFORMATION_SCHEMA.TAG_REFERENCES_ALL_COLUMNS(%s, 'table'))",
                       (fqn,)):
            tfqn = f"{t['TAG_DATABASE']}.{t['TAG_SCHEMA']}.{t['TAG_NAME']}"
            if f"{t['TAG_DATABASE']}.{t['TAG_SCHEMA']}".upper() in ours and t["LEVEL"] == "COLUMN":
                col_tags.setdefault(t["COLUMN_NAME"], []).append(tfqn)
        for t in query(con, f"SELECT * FROM TABLE({db}.INFORMATION_SCHEMA.TAG_REFERENCES(%s, 'table'))", (fqn,)):
            if f"{t['TAG_DATABASE']}.{t['TAG_SCHEMA']}".upper() in ours and t["LEVEL"] == "TABLE":
                obj_tags.append(f"{t['TAG_DATABASE']}.{t['TAG_SCHEMA']}.{t['TAG_NAME']}")
        for col, tags in sorted(col_tags.items()):
            plan.add(sec, f"ALTER {kind} {fqn} {col_kw} {col} UNSET TAG {', '.join(sorted(set(tags)))}")
        if obj_tags:
            plan.add(sec, f"ALTER {kind} {fqn} UNSET TAG {', '.join(sorted(set(obj_tags)))}")

        # LEVEL is TABLE for views too; SCHEMA/DATABASE/ACCOUNT rows are inherited and not ours to unset here
        purposes = sorted({c["PURPOSE"] for c in query(
            con, "SELECT PURPOSE, LEVEL FROM TABLE(SNOWFLAKE.CORE.GET_CONTACTS(%s, %s))", (fqn, kind))
            if c["LEVEL"] in ("TABLE", "VIEW")})
        if purposes:
            plan.add(sec, f"ALTER {kind} {fqn} UNSET CONTACT {', '.join(purposes)}")

        for c in query(con, f"SELECT column_name FROM {db}.INFORMATION_SCHEMA.COLUMNS WHERE table_schema = %s "
                            f"AND table_name = %s AND comment IS NOT NULL ORDER BY ordinal_position",
                       (schema.upper(), o["TABLE_NAME"])):
            plan.add(sec, f"ALTER {kind} {fqn} {col_kw} {c['COLUMN_NAME']} UNSET COMMENT")
        if o["COMMENT"]:
            plan.add(sec, f"ALTER {kind} {fqn} UNSET COMMENT")

        if o["TABLE_OWNER"] and o["TABLE_OWNER"].upper() != owner_role.upper():
            plan.add(sec, f"GRANT OWNERSHIP ON {kind} {fqn} TO ROLE {owner_role} COPY CURRENT GRANTS")


def plan_governance_schema(con, m: dict, plan: Plan) -> None:
    db, gov = m["snowflake"]["database"], m["snowflake"]["governance_schema"]
    if not query(con, f"SHOW SCHEMAS LIKE {lit(gov)} IN DATABASE {db}"):
        return
    for p in query(con, f"SHOW MASKING POLICIES IN SCHEMA {db}.{gov}"):
        pfqn = f"{db}.{gov}.{p['name']}"
        for r in query(con, f"SELECT * FROM TABLE({db}.INFORMATION_SCHEMA.POLICY_REFERENCES(POLICY_NAME => %s))",
                       (pfqn,)):
            if r["REF_ENTITY_DOMAIN"] == "TAG":
                plan.add("governance schema", f"ALTER TAG {r['REF_DATABASE_NAME']}.{r['REF_SCHEMA_NAME']}."
                                              f"{r['REF_ENTITY_NAME']} UNSET MASKING POLICY {pfqn}")
    plan.add("governance schema", f"DROP SCHEMA IF EXISTS {db}.{gov}")


# ------------------------------------------------------------------ lineage + archive
def lineage_delete(mapping: pathlib.Path, inventory: pathlib.Path, apply: bool) -> dict:
    # deleting edges that are already gone returns 394919, so only undo a push this work dir recorded
    if not (EXPORTS / "lineage_push_results.json").exists():
        return {"skipped": "no exports/lineage_push_results.json: no external lineage push recorded here"}
    if not inventory.exists():
        return {"skipped": f"{inventory} not found; external edges (if any) are left in place"}
    cmd = [sys.executable, str(ROOT / "scripts" / "push_openlineage.py"), "--delete",
           "--mapping", str(mapping), "--inventory", str(inventory)]
    if not apply:
        return {"plan": " ".join(cmd[1:])}
    r = subprocess.run(cmd, cwd=WORK, capture_output=True, text=True)
    return {"returncode": r.returncode, "output": (r.stdout + r.stderr)[-2000:]}


def archive(keep_export: bool) -> pathlib.Path:
    dest = writable(WORK / "archive" / f"reset_{time.strftime('%Y%m%d_%H%M%S')}")
    for src in (EXPORTS, GENERATED):
        if not src.exists():
            continue
        target = writable(dest / src.name)
        for f in src.iterdir():
            if keep_export and src == EXPORTS and f.name in KEEP_WITH_EXPORT:
                continue
            shutil.move(str(f), str(target / f.name))
    return dest


# ------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser(description="Soft reset of the demo to its pre-migration state")
    ap.add_argument("--apply", action="store_true", help="execute (default is a dry run)")
    ap.add_argument("--keep-export", action="store_true", help="keep exports/inventory.json and assessment.md")
    ap.add_argument("--owner-role", default="ACCOUNTADMIN", help="role that owned the objects after 01_demo_setup.sql")
    ap.add_argument("--mapping", default=str(MAPPING))
    ap.add_argument("--generated", default=str(GENERATED),
                    help="generated SQL to undo from (e.g. archive/reset_<ts>/generated after an earlier reset)")
    ap.add_argument("--connection")
    args = ap.parse_args()

    mapping = pathlib.Path(args.mapping)
    m = yaml.safe_load(mapping.read_text())
    sf_m = m["snowflake"]
    print(f"work dir: {WORK}\nscope: {sf_m['database']}.{sf_m['schema']} (keep objects), "
          f"{sf_m['database']}.{sf_m['governance_schema']} (drop), glossary domain '{m['glossary']['domain']}', "
          f"listing {((m.get('data_products') or {}).get('listing') or {}).get('listing', '-')}")

    lin = lineage_delete(mapping, EXPORTS / "inventory.json", args.apply)
    if "plan" in lin:
        print(f"\n[external lineage]\n  python3 {lin['plan']}")
    elif "skipped" in lin:
        print(f"\n[external lineage]\n  skip: {lin['skipped']}")
    else:
        print(f"\n[external lineage] push_openlineage.py --delete exit {lin['returncode']}")
        print("  " + lin["output"].strip().replace("\n", "\n  "))

    plan = Plan()
    generated = pathlib.Path(args.generated)
    with connect(args.connection or sf_m.get("connection")) as con:
        con.cursor().execute("USE ROLE ACCOUNTADMIN")
        plan_listing(con, m, plan)
        plan_glossary(con, m, plan, generated)
        plan_data_objects(con, m, plan, generated, args.owner_role)
        plan_governance_schema(con, m, plan)

        section = None
        for sec, sql in plan.steps:
            if sec != section:
                print(f"\n[{sec}]")
                section = sec
            print(f"  {sql}")
        print(f"\n{len(plan.steps)} statements")
        if not args.apply:
            print("dry run: add --apply to execute (Collibra is not touched)")
            return

        results, failed = [], 0
        cur = con.cursor()
        for sec, sql in plan.steps:
            try:
                cur.execute(sql)
                row = cur.fetchone() if cur.description else None
                if row and isinstance(row[0], str) and row[0].lstrip().startswith("{"):
                    doc = json.loads(row[0])
                    if doc.get("error"):
                        raise RuntimeError(doc.get("errorMessage") or doc.get("message") or row[0][:300])
                results.append({"section": sec, "sql": sql, "status": "ok"})
            except Exception as e:  # noqa: BLE001 - record and keep going; each statement is independent
                msg = str(e)[:400]
                status = "benign" if BENIGN.search(msg) else "failed"
                failed += status == "failed"
                results.append({"section": sec, "sql": sql, "status": status, "error": msg})
                print(f"  {status.upper()} {sql[:120]}\n         {msg[:200]}")

    dest = archive(args.keep_export)
    (dest / "reset_results.json").write_text(json.dumps({"lineage": lin, "statements": results}, indent=2))
    ok = sum(r["status"] == "ok" for r in results)
    print(f"\napplied {ok}, benign {len(results) - ok - failed}, failed {failed}")
    print(f"archived run artifacts -> {dest}")
    print("next: python3 scripts/migration_status.py (expect NEXT: assess)")
    sys.exit(1 if failed or lin.get("returncode") else 0)


if __name__ == "__main__":
    main()
