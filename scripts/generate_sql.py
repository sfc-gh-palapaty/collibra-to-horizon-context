"""Generate Snowflake Horizon Context migration SQL from a Collibra inventory.

Reads exports/inventory.json (scripts/collibra_export.py) and config/mapping.yaml, writes
generated/APPLY_NN_*.sql. Nothing is executed here; run scripts/apply_migration.py.

    01 governance schema      05 contacts           09 glossary drafts     13 data product listing
    02 tags                   06 classification     10 data quality (DMFs)
    03 comments               07 reference data     11 policies (masking / row access)
    04 ownership              08 semantic view      12 glossary approve, relationships, representations

Run:
    python3 scripts/generate_sql.py
    python3 scripts/generate_sql.py --mapping config/mapping.yaml --inventory exports/inventory.json --out generated
"""
from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
from collections import defaultdict

import yaml

from paths import EXPORTS, GENERATED, MAPPING, ROOT, writable  # noqa: E402,F401

GLOSSARY_TYPES = ("Business Term", "KPI", "Business Dimension", "Data Category", "Policy", "Standard", "Regulation")


def q(value: str) -> str:
    """Single-quoted SQL string literal."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def dollar(payload: dict) -> str:
    """JSON payload as a $$-quoted constant (no backslash processing, safe for SYSTEM$ glossary calls)."""
    s = json.dumps(payload, ensure_ascii=False)
    if "$$" in s:
        raise ValueError(f"payload contains $$: {s[:80]}")
    return f"$${s}$$"


def ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name).upper().strip("_")


def snake(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def tag_value(value: str) -> str:
    return re.sub(r"\s+", "_", str(value).strip()).upper()


class Inventory:
    def __init__(self, inv: dict):
        self.raw = inv
        self.assets = {a["id"]: a for a in inv["assets"]}
        self.by_type: dict[str, list[dict]] = defaultdict(list)
        for a in inv["assets"]:
            self.by_type[a["type"]].append(a)
        self._out: dict[tuple[str, str], list[str]] = defaultdict(list)
        self._in: dict[tuple[str, str], list[str]] = defaultdict(list)
        for r in inv["relations"]:
            self._out[(r["source_id"], r["role"])].append(r["target_id"])
            self._in[(r["target_id"], r["role"])].append(r["source_id"])

    def out(self, asset: dict, role: str, type_name: str | None = None) -> list[dict]:
        res = [self.assets[i] for i in self._out[(asset["id"], role)] if i in self.assets]
        return [a for a in res if type_name is None or a["type"] == type_name or type_name in a["type_chain"]]

    def inn(self, asset: dict, role: str, type_name: str | None = None) -> list[dict]:
        res = [self.assets[i] for i in self._in[(asset["id"], role)] if i in self.assets]
        return [a for a in res if type_name is None or a["type"] == type_name or type_name in a["type_chain"]]

    def attr(self, asset: dict, name: str, default=None):
        vals = asset["attributes"].get(name)
        if not vals:
            return default
        v = vals[0]
        # Collibra rich-text attributes come back as escaped HTML
        return html.unescape(re.sub(r"<[^>]+>", "", v)).strip() if isinstance(v, str) else v

    def owner(self, asset: dict, role: str = "Owner", prefer: str = "direct") -> str | None:
        resp = [r for r in asset["responsibilities"] if r["role"] == role]
        direct = [r for r in resp if not r["inherited"]]
        pick = (direct or resp) if prefer == "direct" else (resp or direct)
        return pick[0]["owner_name"] if pick else None


class Generator:
    def __init__(self, inv: dict, mapping: dict):
        self.inv = Inventory(inv)
        self.m = mapping
        sf = mapping["snowflake"]
        self.db, self.schema = sf["database"], sf["schema"]
        self.gov = f"{self.db}.{sf['governance_schema']}"
        self.prefix = f"{self.db}.{self.schema}."
        self.warnings: list[str] = []
        self.retired: list[str] = []
        # Snowflake objects and columns present in Collibra
        self.objects = [a for t in ("Table", "Database View") for a in self.inv.by_type[t]
                        if a["name"].upper().startswith(self.prefix.upper())]
        self.columns: dict[str, list[dict]] = {}
        for o in self.objects:
            self.columns[o["id"]] = sorted(self.inv.inn(o, "is part of", "Column"),
                                           key=lambda c: float(self.inv.attr(c, "Column Position", 0) or 0))
        self.col_parent = {c["id"]: o for o in self.objects for c in self.columns[o["id"]]}
        self.gdomain = mapping["glossary"]["domain"]

    # ------------------------------------------------------------ helpers
    def kind(self, obj: dict) -> str:
        return "VIEW" if obj["type"] == "Database View" else "TABLE"

    def fqn(self, a: dict) -> str:
        return a["name"].upper()

    def col_name(self, col: dict) -> str:
        return col["display_name"].upper()

    def set_tag_sql(self, target: dict, tags: dict[str, str]) -> str:
        assigns = ", ".join(f"{t} = {q(v)}" for t, v in sorted(tags.items()))
        if target["id"] in self.col_parent:
            parent = self.col_parent[target["id"]]
            return (f"ALTER {self.kind(parent)} {self.fqn(parent)} MODIFY COLUMN {self.col_name(target)} "
                    f"SET TAG {assigns};")
        return f"ALTER {self.kind(target)} {self.fqn(target)} SET TAG {assigns};"

    def header(self, title: str, note: str = "") -> list[str]:
        lines = [f"-- {title}", "-- Generated by scripts/generate_sql.py from exports/inventory.json + config/mapping.yaml"]
        if note:
            lines.append(f"-- {note}")
        return lines + ["", f"USE DATABASE {self.db};", ""]

    def term_ref(self, a: dict) -> str:
        return f"{self.gdomain}.{a['name']}"

    # ------------------------------------------------------------ 01
    def governance_schema(self) -> str:
        out = self.header("APPLY_01_GOVERNANCE_SCHEMA.sql: schema for migrated tags, policies, contacts, DMFs")
        out.append(f"CREATE SCHEMA IF NOT EXISTS {self.gov} COMMENT = "
                   f"{q('Governance objects migrated from Collibra community ' + self.inv.raw['source']['community'])};")
        roles = sorted(set(self.m["owners"]["roles"].values()))
        for r in roles:
            out.append(f"GRANT USAGE ON SCHEMA {self.gov} TO ROLE {r};")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 02
    def tag_assignments(self) -> dict[str, dict[str, str]]:
        """asset id -> {GOV.TAG: value}"""
        tm, at = self.m["tags"], self.m["attribute_tags"]
        res: dict[str, dict[str, str]] = defaultdict(dict)
        gov = self.gov

        def put(a: dict, tag: str, value: str) -> None:
            res[a["id"]][f"{gov}.{tag}"] = value

        targets = list(self.objects) + [c for o in self.objects for c in self.columns[o["id"]]]
        for a in targets:
            for t in a["tags"]:
                if ":" in t:
                    k, v = t.split(":", 1)
                    if k in tm["key_map"]:
                        put(a, tm["key_map"][k], tag_value(v))
                    else:
                        self.warnings.append(f"unmapped tag key '{k}' on {a['name']}")
                elif t in tm["flag_map"]:
                    put(a, tm["flag_map"][t]["tag"], tm["flag_map"][t]["value"])
                else:
                    self.warnings.append(f"unmapped tag '{t}' on {a['name']}")
            for aname, spec in at.items():
                v = self.inv.attr(a, aname)
                if v is None:
                    continue
                if "when_true" in spec:
                    if v is True or str(v).lower() == "true":
                        put(a, spec["tag"], spec["when_true"])
                else:
                    put(a, spec["tag"], tag_value(v))
            if a in self.objects:
                put(a, self.m["domains"]["tag"], a["domain"])
                if a.get("status") and tm.get("status_tag"):
                    put(a, tm["status_tag"], tag_value(a["status"]))

        pol = self.m["policies"]
        for a in targets:
            regs = sorted(r["name"] for r in self.inv.inn(a, "regulates", "Regulation"))
            if regs:
                put(a, pol["regulation_tag"], ",".join(regs))
            gp = self.inv.out(a, "governed by", "Policy")
            if gp:
                put(a, pol["policy_tag"], ",".join(sorted(p["name"] for p in gp)))
            dc = self.inv.out(a, "governed by", "Data Contract")
            if dc:
                put(a, self.m["data_quality"]["contract_tag"], ",".join(sorted(x["name"] for x in dc)))
            dps = self.inv.inn(a, "represents", "Data Product")
            if dps:
                put(a, self.m["data_products"]["tag"], ",".join(sorted(x["name"] for x in dps)))
            ais = self.inv.inn(a, "represents", "AI Use Case")
            if ais:
                put(a, self.m["ai"]["use_case_tag"], ",".join(sorted(x["name"] for x in ais)))
            for cs in self.inv.out(a, "allowed value set", "Code Set"):
                put(a, self.m["reference_data"]["column_tag"],
                    f"{self.db}.{self.schema}.{self.m['reference_data']['table_prefix']}{ident(cs['name'])}")
        return res

    def tags(self) -> str:
        assigns = self.tag_assignments()
        enumerable = set(self.m["tags"]["key_map"].values()) | {v["tag"] for v in self.m["tags"]["flag_map"].values()} \
            | {v["tag"] for v in self.m["attribute_tags"].values()} | {self.m["tags"].get("status_tag")}
        values: dict[str, set[str]] = defaultdict(set)
        for tags in assigns.values():
            for t, v in tags.items():
                values[t].add(v)
        out = self.header("APPLY_02_TAGS.sql: Collibra tags, attributes, domains, statuses, governance links -> object tags",
                          "Enumerable tags get ALLOWED_VALUES. CREATE TAG IF NOT EXISTS does not widen an existing tag's values.")
        for t in sorted(values):
            short = t.split(".")[-1]
            comment = q(f"Migrated from Collibra ({short})")
            if short in enumerable:
                allowed = ", ".join(q(v) for v in sorted(values[t]))
                out.append(f"CREATE TAG IF NOT EXISTS {t} ALLOWED_VALUES {allowed} COMMENT = {comment};")
            else:
                out.append(f"CREATE TAG IF NOT EXISTS {t} COMMENT = {comment};")
        out.append("")
        for aid, tags in sorted(assigns.items(), key=lambda kv: self.inv.assets[kv[0]]["name"]):
            out.append(self.set_tag_sql(self.inv.assets[aid], tags))
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 03
    def comments(self) -> str:
        d = self.m["descriptions"]
        out = self.header("APPLY_03_COMMENTS.sql: Collibra descriptions -> object and column comments")
        for o in self.objects:
            desc = self.inv.attr(o, d["object_attribute"])
            if desc:
                out.append(f"COMMENT ON {self.kind(o)} {self.fqn(o)} IS {q(d['prefix'] + desc)};")
            for c in self.columns[o["id"]]:
                cd = self.inv.attr(c, d["column_attribute"])
                if cd and o["type"] == "Database View":
                    out.append(f"ALTER VIEW {self.fqn(o)} ALTER COLUMN {self.col_name(c)} COMMENT {q(d['prefix'] + cd)};")
                elif cd:
                    out.append(f"COMMENT ON COLUMN {self.fqn(o)}.{self.col_name(c)} IS {q(d['prefix'] + cd)};")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 04
    def owner_role(self, o: dict) -> str | None:
        """Role that owns o after APPLY_04, or None when ownership is not migrated for it."""
        o_m = self.m["owners"]
        if not o_m.get("grant_ownership", True):
            return None
        who = self.inv.owner(o, "Owner", o_m.get("prefer", "direct"))
        return o_m["roles"].get(who) if who else None

    def ownership(self) -> str:
        o_m = self.m["owners"]
        out = self.header("APPLY_04_OWNERSHIP.sql: Collibra Owner responsibility -> role ownership",
                          "Direct responsibilities win over community-inherited ones.")
        if not o_m.get("grant_ownership", True):
            return "\n".join(out + ["-- grant_ownership disabled in mapping"]) + "\n"
        for o in self.objects:
            role = self.owner_role(o)
            if not role:
                who = self.inv.owner(o, "Owner", o_m.get("prefer", "direct"))
                self.warnings.append(f"no role mapping for owner '{who}' of {o['name']}")
                continue
            out.append(f"GRANT OWNERSHIP ON {self.kind(o)} {self.fqn(o)} TO ROLE {role} COPY CURRENT GRANTS;")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 05
    def contacts(self) -> str:
        c_m = self.m["contacts"]
        out = self.header("APPLY_05_CONTACTS.sql: Collibra stewardship responsibilities -> Snowflake contacts")
        used: set[str] = set()
        sets: list[str] = []
        for o in self.objects:
            assigns = {}
            for crole, purpose in c_m["purposes"].items():
                who = self.inv.owner(o, crole, self.m["owners"].get("prefer", "direct"))
                if who and who in c_m["people"]:
                    assigns[purpose] = f"{self.gov}.{c_m['people'][who]['contact']}"
                    used.add(who)
                elif who:
                    self.warnings.append(f"no contact mapping for '{who}' ({crole}) on {o['name']}")
            if assigns:
                sets.append(f"ALTER {self.kind(o)} {self.fqn(o)} SET CONTACT "
                            + ", ".join(f"{p} = {c}" for p, c in sorted(assigns.items())) + ";")
        for who in sorted(used):
            p = c_m["people"][who]
            name = f"{self.gov}.{p['contact']}"
            if p.get("users"):
                body = "USERS = (" + ", ".join(q(u) for u in p["users"]) + ")"
            elif p.get("email"):
                body = f"EMAIL_DISTRIBUTION_LIST = {q(p['email'])}"
            else:
                body = f"URL = {q(p['url'])}"
            out.append(f"CREATE CONTACT IF NOT EXISTS {name} {body} COMMENT = {q('Collibra: ' + who)};")
        return "\n".join(out + [""] + sets) + "\n"

    # ------------------------------------------------------------ 06
    def classification(self) -> str:
        cl = self.m["classification"]
        out = self.header("APPLY_06_CLASSIFICATION.sql: Collibra Data Categories -> Snowflake classification system tags",
                          "Applies SNOWFLAKE.CORE.PRIVACY_CATEGORY / SEMANTIC_CATEGORY as Collibra-confirmed classifications.")
        out.append(f"CREATE TAG IF NOT EXISTS {self.gov}.{cl['data_category_tag']} COMMENT = 'Collibra Data Category';")
        for dc in self.inv.by_type["Data Category"]:
            privacy = cl["data_category_map"].get(dc["name"])
            if not privacy:
                self.warnings.append(f"Data Category '{dc['name']}' has no privacy_category mapping")
            for col in self.inv.out(dc, "categorizes", "Column"):
                if col["id"] not in self.col_parent:
                    continue
                tags = {f"{self.gov}.{cl['data_category_tag']}": dc["name"]}
                if privacy:
                    tags["SNOWFLAKE.CORE.PRIVACY_CATEGORY"] = privacy
                for needle, sem in cl["semantic_category_by_column"].items():
                    if needle in self.col_name(col):
                        tags["SNOWFLAKE.CORE.SEMANTIC_CATEGORY"] = sem
                out.append(self.set_tag_sql(col, tags))
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 07
    def reference_data(self) -> str:
        rd = self.m["reference_data"]
        out = self.header("APPLY_07_REFERENCE_DATA.sql: Collibra Code Sets -> reference tables")
        for cs in self.inv.by_type["Code Set"]:
            t = f"{self.db}.{self.schema}.{rd['table_prefix']}{ident(cs['name'])}"
            out.append(f"CREATE OR REPLACE TABLE {t} (CODE STRING NOT NULL, DESCRIPTION STRING, EXAMPLE STRING, "
                       f"SOURCE STRING DEFAULT 'collibra') COMMENT = {q(self.inv.attr(cs, 'Description', cs['name']))};")
            vals = sorted(self.inv.inn(cs, "is part of", "Code Value"), key=lambda v: v["display_name"])
            if vals:
                rows = ", ".join(f"({q(v['display_name'])}, {q(self.inv.attr(v, 'Description', ''))}, "
                                 f"{q(self.inv.attr(v, 'Descriptive Example', ''))})" for v in vals)
                out.append(f"INSERT INTO {t} (CODE, DESCRIPTION, EXAMPLE) VALUES {rows};")
            out.append("")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 08
    def sv_name(self) -> str:
        return f"{self.db}.{self.schema}.{self.m['glossary']['semantic_view']['name']}"

    def semantic_view_parts(self):
        sv = self.m["glossary"]["semantic_view"]
        base = next(o for o in self.objects if o["display_name"].upper() == sv["base_table"].upper())
        ent = sv["entity"]
        cols = {self.col_name(c): c for c in self.columns[base["id"]]}
        pii_tag = self.m["attribute_tags"].get("Personally Identifiable Information", {})
        dims, facts, metrics = [], [], []
        # dimensions: base-table columns represented by a Business Term or Business Dimension, PII excluded
        for cname, col in cols.items():
            if str(self.inv.attr(col, "Personally Identifiable Information", "")).lower() == "true":
                continue
            reps = self.inv.inn(col, "represents", "Business Term") + self.inv.inn(col, "represents", "Business Dimension")
            if not reps or self.inv.inn(col, "is calculated using", "KPI"):
                continue
            syn = sorted({r["name"].lower() for r in reps} | {s for r in reps for s in self.synonyms(r)})
            comment = "; ".join(self.inv.attr(r, "Definition") or self.inv.attr(r, "Description") or r["name"] for r in reps)
            dims.append((snake(cname), cname, syn, comment))
        # facts + metrics from KPIs
        for k in self.inv.by_type["KPI"]:
            calc = self.inv.attr(k, "Calculation Rule")
            if not calc:
                self.warnings.append(f"KPI {k['name']} has no Calculation Rule; skipped in semantic view")
                continue
            expr = calc
            for cname in sorted(cols, key=len, reverse=True):
                expr = re.sub(rf"(?<![\w.]){cname}(?!\w)", f"{ent}.{cname}", expr, flags=re.I)
            for c in self.inv.out(k, "is calculated using", "Column"):
                cname = self.col_name(c)
                if cname in cols and snake(cname) not in [f[0] for f in facts] and not re.match(r".*_ID$", cname):
                    facts.append((snake(cname), cname, self.inv.attr(c, "Description", "")))
            terms = self.inv.out(k, "synonym", "Business Term")
            syn = sorted({t["name"].lower() for t in terms} | {s for t in terms for s in self.synonyms(t)})
            metrics.append((snake(k["name"]), expr, syn, self.inv.attr(k, "Description", k["name"]), k))
        return base, ent, sv, dims, facts, metrics

    def synonyms(self, term: dict) -> list[str]:
        return sorted(s["name"].lower() for s in self.inv.out(term, "synonym", "Business Term") if self.is_synonym_term(s))

    def is_synonym_term(self, a: dict) -> bool:
        return a["type"] == "Business Term" and str(self.inv.attr(a, "Definition", "")).startswith("Synonym of ")

    def semantic_view(self) -> str:
        base, ent, sv, dims, facts, metrics = self.semantic_view_parts()
        out = self.header("APPLY_08_SEMANTIC_VIEW.sql: Collibra KPIs + Business Dimensions + term synonyms -> semantic view")
        def syn_clause(s):
            return f" WITH SYNONYMS = ({', '.join(q(x) for x in s)})" if s else ""
        lines = [f"CREATE OR REPLACE SEMANTIC VIEW {self.sv_name()}",
                 "  TABLES (",
                 f"    {ent} AS {self.fqn(base)} PRIMARY KEY ({sv['primary_key']})"
                 f" COMMENT = {q(self.inv.attr(base, 'Description', base['name']))}",
                 "  )"]
        if facts:
            lines.append("  FACTS (")
            lines.append(",\n".join(f"    {ent}.{n} AS {ent}.{c} COMMENT = {q(d or c)}" for n, c, d in facts))
            lines.append("  )")
        if dims:
            lines.append("  DIMENSIONS (")
            lines.append(",\n".join(f"    {ent}.{n} AS {ent}.{c}{syn_clause(s)} COMMENT = {q(cm)}" for n, c, s, cm in dims))
            lines.append("  )")
        lines.append("  METRICS (")
        lines.append(",\n".join(f"    {ent}.{n} AS {e}{syn_clause(s)} COMMENT = {q(d)}" for n, e, s, d, _ in metrics))
        lines.append("  )")
        lines.append(f"  COMMENT = {q('Migrated from Collibra KPIs, Business Dimensions and glossary synonyms')};")
        out.append("\n".join(lines))
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 09 / 12 glossary
    def glossary_assets(self) -> list[dict]:
        res = []
        for t in GLOSSARY_TYPES:
            for a in self.inv.by_type[t]:
                if self.m["glossary"].get("fold_synonym_terms") and self.is_synonym_term(a):
                    continue
                res.append(a)
        return res

    def action(self, a: dict) -> str:
        return self.m["glossary"]["status_actions"].get(a.get("status") or "", "draft")

    def glossary_draft(self) -> str:
        g = self.m["glossary"]
        out = self.header("APPLY_09_GLOSSARY_DRAFT.sql: Collibra glossary, metrics, policies -> Business Glossary drafts (PrPr)",
                          "SYSTEM$ glossary functions return a JSON envelope; apply_migration.py checks 'error'.")
        out.append(f"SELECT SYSTEM$CREATE_GLOSSARY_DOMAIN({q(self.gdomain)}, {q(g['domain_description'])});")
        base = None
        try:
            base = self.semantic_view_parts()[0]
        except StopIteration:
            pass
        for a in self.glossary_assets():
            kind = g["kinds"][a["type"]]
            desc = (self.inv.attr(a, "Definition") or self.inv.attr(a, "Description")
                    or self.inv.attr(a, "Scope") or a["name"])
            ex = self.inv.attr(a, "Descriptive Example")
            if ex:
                desc = f"{desc} Example: {ex}"
            payload = {"name": a["name"], "domainName": self.gdomain, "itemKind": kind, "description": desc}
            syn = [s["name"] for s in self.inv.out(a, "synonym", "Business Term") if self.is_synonym_term(s)]
            if syn:
                payload["synonyms"] = sorted(syn)
            if kind == "METRIC":
                calc = self.inv.attr(a, "Calculation Rule")
                if calc:
                    payload["formula"] = calc
                if base is not None:
                    payload["formulaSource"] = self.fqn(base)
            out.append(f"SELECT SYSTEM$DRAFT_GLOSSARY_TERM({dollar(payload)});")
        return "\n".join(out) + "\n"

    def glossary_approve(self) -> str:
        g = self.m["glossary"]
        out = self.header("APPLY_12_GLOSSARY_APPROVE.sql: approve migrated terms by FQN, then relationships and representations",
                          "Never uses no-arg APPROVE_ALL_* (that approves the whole account's draft queue).")
        assets = self.glossary_assets()
        active = {a["id"] for a in assets if self.action(a) in ("approve", "retire")}
        out.append("-- terms")
        for a in assets:
            act = self.action(a)
            if act in ("approve", "retire"):
                out.append(f"SELECT SYSTEM$APPROVE_GLOSSARY_TERM({q(self.term_ref(a))});")
            if act == "retire":
                self.retired.append(self.term_ref(a))
                out.append(f"SELECT SYSTEM$UPDATE_GLOSSARY_TERM({q(self.term_ref(a))}, {dollar({'status': 'DELETED'})});")
            if act == "draft":
                out.append(f"-- {a['name']}: Collibra status {a.get('status')} -> left as DRAFT for steward review")

        out.append("")
        out.append("-- relationships (both endpoints must be approved)")
        rels: set[tuple[str, str, str]] = set()
        rmap = g["relationship_map"]
        for a in assets:
            if a["id"] not in active:
                continue
            for tgt in self.inv.out(a, "groups"):
                if tgt["id"] in active:
                    rels.add((a["id"], tgt["id"], rmap["groups"]))
            if a["type"] == "KPI":
                for tgt in self.inv.out(a, "synonym", "Business Term"):
                    if tgt["id"] in active:
                        rels.add((a["id"], tgt["id"], rmap["synonym"]))
            if a["type"] == "Standard":
                for pol in self.inv.out(a, "is included in", "Policy"):
                    if pol["id"] in active:
                        rels.add((pol["id"], a["id"], "HAS_PART"))
            if a["type"] in ("Policy", "Regulation"):
                cols = (self.inv.inn(a, "governed by") if a["type"] == "Policy" else self.inv.out(a, "regulates"))
                for col in cols:
                    for term in self.inv.inn(col, "represents", "Business Term"):
                        if term["id"] in active:
                            rels.add((a["id"], term["id"], "APPLIES_TO"))
            if a["type"] == "Data Category":
                for col in self.inv.out(a, "categorizes"):
                    for term in self.inv.inn(col, "represents", "Business Term"):
                        if term["id"] in active:
                            rels.add((a["id"], term["id"], "CLASSIFIES"))
        for s, t, typ in sorted(rels, key=lambda r: (self.inv.assets[r[0]]["name"], self.inv.assets[r[1]]["name"])):
            out.append(f"SELECT SYSTEM$CREATE_GLOSSARY_RELATIONSHIP({q(self.term_ref(self.inv.assets[s]))}, "
                       f"{q(self.term_ref(self.inv.assets[t]))}, {q(typ)});")

        out.append("")
        out.append("-- representations: approved -> CREATE (active), draft -> DRAFT (pending steward review)")
        role = g["representation_role"]
        sv_metrics = {}
        try:
            _, ent, sv, _, _, metrics = self.semantic_view_parts()
            sv_metrics = {m[4]["id"]: (ent.upper(), m[0].upper()) for m in metrics}  # unquoted names resolve upper
        except StopIteration:
            pass
        for a in assets:
            refs: list[dict] = []
            targets = (self.inv.out(a, "represents") if a["type"] in ("Business Term", "Business Dimension")
                       else self.inv.out(a, "categorizes") if a["type"] == "Data Category"
                       else self.inv.inn(a, "governed by") if a["type"] == "Policy"
                       else self.inv.out(a, "regulates") if a["type"] == "Regulation" else [])
            for tgt in targets:
                if tgt["id"] in self.col_parent:
                    parent = self.col_parent[tgt["id"]]
                    refs.append({"refType": "COLUMN", "fqn": self.fqn(parent), "dimensionName": self.col_name(tgt)})
                elif tgt in self.objects:
                    refs.append({"refType": self.kind(tgt), "fqn": self.fqn(tgt), "objectName": tgt["display_name"].upper()})
                elif tgt["type"] == "Code Set":
                    t = f"{self.db}.{self.schema}.{self.m['reference_data']['table_prefix']}{ident(tgt['name'])}"
                    refs.append({"refType": "TABLE", "fqn": t, "objectName": t.split(".")[-1]})
            for cv in self.inv.out(a, "has code", "Code Value"):
                for cs in self.inv.out(cv, "is part of", "Code Set"):
                    t = f"{self.db}.{self.schema}.{self.m['reference_data']['table_prefix']}{ident(cs['name'])}"
                    ref = {"refType": "TABLE", "fqn": t, "objectName": t.split(".")[-1]}
                    if ref not in refs:
                        refs.append(ref)
            for ref in refs:
                fn = "CREATE_GLOSSARY_ASSOCIATION" if a["id"] in active else "DRAFT_GLOSSARY_ASSET"
                out.append(f"SELECT SYSTEM${fn}({q(self.term_ref(a))}, {dollar(ref)}, {q(role)});")
            if a["id"] in sv_metrics:
                ent, mname = sv_metrics[a["id"]]
                ref = {"refType": "SEMANTIC_VIEW", "fqn": self.sv_name(), "subObjectType": "METRIC",
                       "entityQualifier": ent, "subObjectName": mname}
                fn = "CREATE_GLOSSARY_ASSOCIATION" if a["id"] in active else "DRAFT_GLOSSARY_ASSET"
                out.append(f"SELECT SYSTEM${fn}({q(self.term_ref(a))}, {dollar(ref)}, "
                           f"{q(g['semantic_view']['representation_role'])});")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 10
    def data_quality(self) -> str:
        dq = self.m["data_quality"]
        out = self.header("APPLY_10_DATA_QUALITY.sql: Collibra DQ rules -> Data Metric Functions with expectations",
                          "Collibra adaptive (ML) rules have no 1:1 equivalent; only explicit rules are migrated.")
        scheduled: set[str] = set()
        body: list[str] = []
        for r in self.inv.by_type["Data Quality Rule"]:
            dim = self.inv.attr(r, "Finding Type")
            spec = dq["dimension_map"].get(dim or "")
            if not spec:
                self.warnings.append(f"DQ rule '{r['name']}' dimension '{dim}' not mapped")
                continue
            governs = self.inv.out(r, "governs")
            if not governs:
                # Rule on a column Collibra never catalogued (e.g. a load timestamp): resolve the table from the
                # rule name prefix "<OBJECT>..." used by Collibra DQ naming conventions.
                head = re.split(r"[ .]", r["name"], maxsplit=1)[0].upper()
                governs = [o for o in self.objects if o["display_name"].upper() == head]
            if not governs:
                self.warnings.append(f"DQ rule '{r['name']}' governs nothing")
                continue
            g = governs[0]
            col = g if g["id"] in self.col_parent else None
            obj = self.col_parent[g["id"]] if col else g
            if obj not in self.objects:
                continue
            pred = self.inv.attr(r, "Predicate", "")
            if dim == "Timeliness" and col is None:
                m = re.search(r"MAX\((\w+)\)", pred, re.I)
                col_name = m.group(1).upper() if m else None
            else:
                col_name = self.col_name(col) if col else None
            exp_name = snake(r["name"])[:60]
            t = self.fqn(obj)
            if t not in scheduled:
                body.append(f"ALTER {self.kind(obj)} {t} SET DATA_METRIC_SCHEDULE = {q(dq['schedule'])};")
                scheduled.add(t)
            if spec.get("custom"):
                thr = self.inv.attr(r, "Threshold", 100)
                ctype = "VARCHAR" if str(self.inv.attr(col, "Technical Data Type", "STRING")).upper() in ("STRING", "VARCHAR", "TEXT") else "NUMBER"
                arg_pred = re.sub(rf"(?<!\w){col_name}(?!\w)", "arg_c", pred, flags=re.I)
                fn = f"{self.gov}.DMF_{ident(r['name'])[:60]}"
                body.append(f"CREATE DATA METRIC FUNCTION IF NOT EXISTS {fn}(arg_t TABLE(arg_c {ctype})) RETURNS NUMBER "
                            f"COMMENT = {q('Collibra DQ rule: ' + r['name'])} AS "
                            f"$$SELECT 100 * COUNT_IF({arg_pred}) / NULLIF(COUNT(*), 0) FROM arg_t$$;")
                # a DMF runs as the table owner; without USAGE its schedule is suspended
                owner = self.owner_role(obj)
                if owner:
                    body.append(f"GRANT USAGE ON FUNCTION {fn}(TABLE({ctype})) TO ROLE {owner};")
                body.append(f"ALTER {self.kind(obj)} {t} ADD DATA METRIC FUNCTION {fn} ON ({col_name}) "
                            f"EXPECTATION {exp_name} (VALUE >= {thr});")
            elif spec.get("table_level"):
                body.append(f"ALTER {self.kind(obj)} {t} ADD DATA METRIC FUNCTION {spec['dmf']} ON () "
                            f"EXPECTATION {exp_name} ({spec['expectation']});")
            else:
                if not col_name:
                    self.warnings.append(f"DQ rule '{r['name']}' needs a column for {spec['dmf']}")
                    continue
                body.append(f"ALTER {self.kind(obj)} {t} ADD DATA METRIC FUNCTION {spec['dmf']} ON ({col_name}) "
                            f"EXPECTATION {exp_name} ({spec['expectation']});")
        return "\n".join(out + body) + "\n"

    # ------------------------------------------------------------ 11
    def policies(self) -> str:
        p = self.m["policies"]
        out = self.header("APPLY_11_POLICIES.sql: Collibra Protect policies -> runtime masking and row access policies",
                          "Policies use CURRENT_ROLE() so role-switch tests behave predictably.")
        names = {a["name"] for a in self.inv.by_type["Policy"]}
        for mp in p.get("masking", []):
            if mp["collibra_policy"] not in names:
                self.warnings.append(f"masking policy source '{mp['collibra_policy']}' not in inventory")
                continue
            fn = f"{self.gov}.{mp['name']}"
            roles = ", ".join(q(r) for r in mp["unmasked_roles"])
            out.append(f"CREATE MASKING POLICY IF NOT EXISTS {fn} AS (val STRING) RETURNS STRING -> "
                       f"CASE WHEN CURRENT_ROLE() IN ({roles}) THEN val ELSE {q(mp['mask_value'])} END "
                       f"COMMENT = {q('Collibra Protect: ' + mp['collibra_policy'])};")
            out.append(f"ALTER TAG {self.gov}.{mp['attach_to_tag']} SET MASKING POLICY {fn};")
        for rp in p.get("row_access", []):
            src = next((a for a in self.inv.by_type["Policy"] if a["name"] == rp["collibra_policy"]), None)
            if not src:
                self.warnings.append(f"row access source '{rp['collibra_policy']}' not in inventory")
                continue
            ent = f"{self.gov}.{rp['entitlements_table']}"
            out.append(f"CREATE TABLE IF NOT EXISTS {ent} (ROLE_NAME STRING NOT NULL, {rp['column']} STRING NOT NULL) "
                       f"COMMENT = {q('Row entitlements migrated from Collibra Protect: ' + rp['collibra_policy'])};")
            for e in rp.get("entitlements", []):
                out.append(f"MERGE INTO {ent} t USING (SELECT {q(e['role'])} AS ROLE_NAME, {q(e['region'])} AS {rp['column']}) s "
                           f"ON t.ROLE_NAME = s.ROLE_NAME AND t.{rp['column']} = s.{rp['column']} "
                           f"WHEN NOT MATCHED THEN INSERT (ROLE_NAME, {rp['column']}) VALUES (s.ROLE_NAME, s.{rp['column']});")
            fn = f"{self.gov}.{rp['name']}"
            exempt = ", ".join(q(r) for r in rp["exempt_roles"])
            out.append(f"CREATE ROW ACCESS POLICY IF NOT EXISTS {fn} AS (row_value STRING) RETURNS BOOLEAN -> "
                       f"CURRENT_ROLE() IN ({exempt}) OR EXISTS (SELECT 1 FROM {ent} e "
                       f"WHERE e.ROLE_NAME = CURRENT_ROLE() AND e.{rp['column']} = row_value) "
                       f"COMMENT = {q('Collibra Protect: ' + rp['collibra_policy'])};")
            for obj in self.inv.inn(src, "governed by"):
                if obj in self.objects:
                    out.append(f"ALTER {self.kind(obj)} {self.fqn(obj)} ADD ROW ACCESS POLICY {fn} ON ({rp['column']});")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ 13
    def listing(self) -> str:
        dp = self.m["data_products"]["listing"]
        out = self.header("APPLY_13_LISTING.sql: Collibra Data Product -> internal Marketplace organization listing")
        if not dp.get("enabled"):
            return "\n".join(out + ["-- listing disabled in mapping"]) + "\n"
        prods = self.inv.by_type["Data Product"]
        if not prods:
            return "\n".join(out + ["-- no Data Product assets"]) + "\n"
        prod = prods[0]
        objs = [o for o in self.inv.out(prod, "represents") if o in self.objects]
        share = f"{dp['share']}"
        out.append(f"CREATE SHARE IF NOT EXISTS {share} COMMENT = {q('Collibra Data Product: ' + prod['name'])};")
        out.append(f"GRANT USAGE ON DATABASE {self.db} TO SHARE {share};")
        out.append(f"GRANT USAGE ON SCHEMA {self.db}.{self.schema} TO SHARE {share};")
        for o in objs:
            out.append(f"GRANT SELECT ON {self.kind(o)} {self.fqn(o)} TO SHARE {share};")
        terms = ", ".join(t["name"] for t in self.inv.out(prod, "relates to", "Business Term"))
        desc = self.inv.attr(prod, "Description", prod["name"])
        manifest = "\n".join([
            f"title: {json.dumps(dp['title'])}",
            f"description: {json.dumps(desc + (' Business terms: ' + terms if terms else ''))}",
            "organization_profile: INTERNAL",
            "organization_targets:",
            "  access:",
            "    - all_internal_accounts: true",
            "locations:",
            "  access_regions:",
        ] + [f"    - name: {json.dumps(r)}" for r in dp.get("access_regions", ["ALL"])])
        out.append(f"CREATE ORGANIZATION LISTING IF NOT EXISTS {dp['listing']} SHARE {share} AS $$\n{manifest}\n$$;")
        return "\n".join(out) + "\n"

    # ------------------------------------------------------------ run
    def files(self) -> dict[str, str]:
        return {
            "APPLY_01_GOVERNANCE_SCHEMA.sql": self.governance_schema(),
            "APPLY_02_TAGS.sql": self.tags(),
            "APPLY_03_COMMENTS.sql": self.comments(),
            "APPLY_04_OWNERSHIP.sql": self.ownership(),
            "APPLY_05_CONTACTS.sql": self.contacts(),
            "APPLY_06_CLASSIFICATION.sql": self.classification(),
            "APPLY_07_REFERENCE_DATA.sql": self.reference_data(),
            "APPLY_08_SEMANTIC_VIEW.sql": self.semantic_view(),
            "APPLY_09_GLOSSARY_DRAFT.sql": self.glossary_draft(),
            "APPLY_10_DATA_QUALITY.sql": self.data_quality(),
            "APPLY_11_POLICIES.sql": self.policies(),
            "APPLY_12_GLOSSARY_APPROVE.sql": self.glossary_approve(),
            "APPLY_13_LISTING.sql": self.listing(),
        }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mapping", default=str(MAPPING))
    ap.add_argument("--inventory", default=str(EXPORTS / "inventory.json"))
    ap.add_argument("--out", default=str(GENERATED))
    args = ap.parse_args()

    gen = Generator(json.loads(pathlib.Path(args.inventory).read_text()), yaml.safe_load(open(args.mapping)))
    out = writable(args.out)
    for name, sql in gen.files().items():
        (out / name).write_text(sql)
        n = sum(1 for line in sql.splitlines() if line.rstrip().endswith(";") and not line.startswith("--"))
        print(f"{name:34s} {n:4d} statements")
    # retired terms disappear after the first run; apply_migration.py treats "not found" on them as done
    (out / "retired_terms.json").write_text(json.dumps(sorted(set(gen.retired)), indent=2))
    for w in sorted(set(gen.warnings)):
        print("WARN", w)


if __name__ == "__main__":
    main()
