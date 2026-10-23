"""Push Collibra lineage to Snowflake Horizon as OpenLineage events (external lineage REST API).

Builds one COMPLETE event per Collibra hop from exports/inventory.json:
  * S3 File (Fields)            -> Snowflake table   : column-level, external -> Snowflake
  * Snowflake view              -> Power BI model    : Snowflake -> external
  * Power BI model              -> Power BI report   : external -> external
Snowflake -> Snowflake hops are skipped by default (native ACCESS_HISTORY lineage already has them) and BI
tools listed in lineage.skip_bi_tools_with_connector are skipped (their Horizon connector harvests them).

    python3 scripts/push_openlineage.py --dry-run     # writes exports/lineage_events.json, no HTTP
    python3 scripts/push_openlineage.py               # POST; results -> exports/lineage_push_results.json
    python3 scripts/push_openlineage.py --delete      # remove the edges this script pushed

PAT: env SNOWFLAKE_PAT or macOS Keychain (lineage.pat_keychain_account / pat_keychain_service). Never printed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import uuid
from collections import defaultdict

import requests
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from paths import EXPORTS, MAPPING, writable  # noqa: E402

SCHEMA_URL = "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent"
FACET = "https://openlineage.io/spec/facets/1-0-0/{}.json"
BI_TYPES = {"Power BI Data Model": "Power BI", "Power BI Report": "Power BI", "Power BI Workspace": "Power BI",
            "Tableau Workbook": "Tableau", "Tableau Data Source": "Tableau"}


def pat(cfg: dict) -> str:
    if os.environ.get("SNOWFLAKE_PAT"):
        return os.environ["SNOWFLAKE_PAT"]
    r = subprocess.run(["security", "find-generic-password", "-a", cfg["pat_keychain_account"],
                        "-s", cfg["pat_keychain_service"], "-w"], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"PAT not found. Store it with: security add-generic-password -U -a {cfg['pat_keychain_account']} "
                 f"-s {cfg['pat_keychain_service']} -w")
    return r.stdout.strip()


class Builder:
    def __init__(self, inv: dict, m: dict):
        self.m, self.lc, self.sf = m, m["lineage"], m["snowflake"]
        self.A = {a["id"]: a for a in inv["assets"]}
        self.rel = inv["relations"]
        self.parent = {}  # column/field id -> parent asset id
        for r in self.rel:
            s, t = self.A.get(r["source_id"]), self.A.get(r["target_id"])
            if s and t and r["role"] == "is part of" and s["type"] in ("Column", "Field"):
                self.parent[s["id"]] = t["id"]
        # fields belong to the S3 File via 'contains' (File contains Field) or 'is part of'
        for r in self.rel:
            s, t = self.A.get(r["source_id"]), self.A.get(r["target_id"])
            if s and t and r["role"] == "contains" and s["type"] == "File" and t["type"] == "Field":
                self.parent[t["id"]] = s["id"]
        self.skipped: list[dict] = []

    # dataset identity --------------------------------------------------------------------------
    def kind(self, a: dict) -> str:
        if a["type"] in ("Table", "Database View"):
            return "snowflake"
        if a["type"] == "File":
            return "s3"
        if a["type"] in BI_TYPES:
            return "bi"
        return "other"

    def dataset(self, a: dict) -> dict:
        k = self.kind(a)
        if k == "snowflake":
            return {"namespace": self.sf["lineage_namespace"], "name": a["name"].upper(),
                    "facets": {"datasetType": {"_producer": self.lc["producer"],
                                               "_schemaURL": FACET.format("DatasetTypeDatasetFacet"),
                                               "datasetType": "VIEW" if a["type"] == "Database View" else "TABLE"}}}
        if k == "s3":
            loc = (a["attributes"].get("File Location") or [a["name"]])[0]
            bucket, _, key = loc.removeprefix("s3://").partition("/")
            return {"namespace": f"s3://{bucket}", "name": key, "facets": {}}
        tool = BI_TYPES[a["type"]]
        ns = f"{tool.lower().replace(' ', '')}://{self.lc.get('bi_namespace', {}).get(tool, 'collibra')}"
        return {"namespace": ns, "name": f"{a['type']}/{a['name']}", "facets": {}}

    def schema_facet(self, a: dict, fields: list[dict]) -> dict:
        return {"_producer": self.lc["producer"], "_schemaURL": FACET.format("SchemaDatasetFacet"),
                "fields": [{"name": f["display_name"],
                            "type": (f["attributes"].get("Technical Data Type") or ["STRING"])[0]} for f in fields]}

    # hops --------------------------------------------------------------------------------------
    def hops(self) -> list[tuple[dict, dict, dict[str, list[str]]]]:
        """(source asset, target asset, {target column: [source columns]})"""
        col_map: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        obj_edges: set[tuple[str, str]] = set()
        for r in self.rel:
            s, t = self.A.get(r["source_id"]), self.A.get(r["target_id"])
            if not s or not t:
                continue
            if r["role"] in ("sources", "targets") and s["type"] in ("Column", "Field") and t["type"] == "Column":
                ps, pt = self.parent.get(s["id"]), self.parent.get(t["id"])
                if ps and pt and ps != pt:
                    col_map[(ps, pt)][t["display_name"].upper()].append(s["display_name"])
                    obj_edges.add((ps, pt))
            elif r["role"] in ("sources", "is source for") and s["type"] not in ("Column", "Field"):
                obj_edges.add((s["id"], t["id"]))
            elif r["role"] == "is target of":  # Power BI model 'is target of' view: view -> model
                obj_edges.add((t["id"], s["id"]))
        out = []
        for ps, pt in sorted(obj_edges, key=lambda e: (self.A[e[0]]["name"], self.A[e[1]]["name"])):
            src, tgt = self.A[ps], self.A[pt]
            ks, kt = self.kind(src), self.kind(tgt)
            reason = None
            if "other" in (ks, kt):
                reason = f"unsupported asset type {src['type']} -> {tgt['type']}"
            elif ks == kt == "snowflake" and not self.lc.get("push_snowflake_to_snowflake"):
                reason = "Snowflake -> Snowflake: native ACCESS_HISTORY lineage"
            else:
                for a in (src, tgt):
                    if a["type"] in BI_TYPES and BI_TYPES[a["type"]] in self.lc.get("skip_bi_tools_with_connector", []):
                        reason = f"{BI_TYPES[a['type']]} harvested by Horizon connector"
            if reason:
                self.skipped.append({"source": src["name"], "target": tgt["name"], "reason": reason})
                continue
            out.append((src, tgt, {k: sorted(set(v)) for k, v in col_map.get((ps, pt), {}).items()}))
        return out

    def event(self, src: dict, tgt: dict, cols: dict[str, list[str]]) -> dict:
        i, o = self.dataset(src), self.dataset(tgt)
        if src["type"] == "File":
            fields = [self.A[f] for f, p in self.parent.items() if p == src["id"] and self.A[f]["type"] == "Field"]
            i["facets"]["schema"] = self.schema_facet(src, sorted(fields, key=lambda f: f["display_name"]))
        if cols:
            o["facets"]["columnLineage"] = {
                "_producer": self.lc["producer"], "_schemaURL": FACET.format("ColumnLineageDatasetFacet"),
                "fields": {c: {"inputFields": [{"namespace": i["namespace"], "name": i["name"], "field": f}
                                               for f in srcs]} for c, srcs in sorted(cols.items())}}
        short = lambda a: a["display_name"].replace(" ", "_")  # noqa: E731
        return {
            "eventType": "COMPLETE",
            "eventTime": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "producer": self.lc["producer"], "schemaURL": SCHEMA_URL,
            "job": {"namespace": self.lc["job_namespace"], "name": f"{short(src)}__to__{short(tgt)}"},
            "run": {"runId": str(uuid.uuid4())},
            "inputs": [i], "outputs": [o],
        }


def edge_count(ev: dict) -> int:
    n = len(ev["inputs"]) * len(ev["outputs"])
    for o in ev["outputs"]:
        n += sum(len(f["inputFields"]) for f in o["facets"].get("columnLineage", {}).get("fields", {}).values())
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mapping", default=str(MAPPING))
    ap.add_argument("--inventory", default=str(EXPORTS / "inventory.json"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--delete", action="store_true", help="delete the object-level edges this script would push")
    args = ap.parse_args()

    m = yaml.safe_load(open(args.mapping))
    b = Builder(json.loads(pathlib.Path(args.inventory).read_text()), m)
    events = [b.event(*h) for h in b.hops()]
    exports = writable(pathlib.Path(args.inventory).resolve().parent)
    total = 0
    for ev in events:
        n = edge_count(ev)
        total += n
        flag = "  OVER max_edges_per_event" if n > m["lineage"]["max_edges_per_event"] else ""
        print(f"event {ev['job']['name']:60s} edges={n}{flag}")
    for s in b.skipped:
        print(f"skip  {s['source']} -> {s['target']}: {s['reason']}")
    print(f"{len(events)} events, {total} edges (account limit {m['lineage']['account_edge_limit']})")
    (exports / "lineage_events.json").write_text(json.dumps({"events": events, "skipped": b.skipped}, indent=2))
    if args.dry_run:
        print(f"dry run -> {exports / 'lineage_events.json'}")
        return

    url = f"https://{m['snowflake']['account_identifier']}.snowflakecomputing.com{m['lineage']['endpoint']}"
    headers = {"Authorization": f"Bearer {pat(m['lineage'])}",
               "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN",
               "Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": "collibra-to-horizon/0.1"}
    results, failed = [], 0
    for ev in events:
        i, o = ev["inputs"][0], ev["outputs"][0]
        if args.delete:
            params = {"sourceNamespace": i["namespace"], "sourceName": i["name"],
                      "sourceDatasetType": i["facets"].get("datasetType", {}).get("datasetType", "External Node"),
                      "targetNamespace": o["namespace"], "targetName": o["name"],
                      "targetDatasetType": o["facets"].get("datasetType", {}).get("datasetType", "External Node")}
            r = requests.delete(url, headers=headers, params=params, timeout=60)
        else:
            r = requests.post(url, headers=headers, data=json.dumps(ev), timeout=60)
        ok = r.status_code < 300
        failed += not ok
        body = r.text[:500]
        results.append({"job": ev["job"]["name"], "status": r.status_code, "body": body})
        hint = "  (394919: a Snowflake object is not visible to the PAT role)" if "394919" in body else ""
        print(f"{'DELETE' if args.delete else 'POST'} {ev['job']['name']:60s} HTTP {r.status_code}"
              f"{'' if ok else '  ' + body[:200]}{hint}")
    (exports / "lineage_push_results.json").write_text(json.dumps(results, indent=2))
    if not args.delete:
        db, sch = m["snowflake"]["database"], m["snowflake"]["schema"]
        print("verify:\n  SELECT SOURCE_OBJECT_NAME, SOURCE_OBJECT_DOMAIN, TARGET_OBJECT_NAME, TARGET_OBJECT_DOMAIN, DISTANCE\n"
              f"  FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE('{db}.{sch}.STAGING_ORDERS', 'TABLE', 'UPSTREAM', 2));")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
