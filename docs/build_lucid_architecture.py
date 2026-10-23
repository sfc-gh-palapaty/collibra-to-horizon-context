"""Build Lucid Standard Import JSON for the Collibra -> Horizon Context migration architecture."""
import json

COLS = {  # container x, title, shape fill, container fill
    "A": (20, "Collibra (source catalog)", "#F3F4F6", "#FAFAFA"),
    "B": (480, "Migration kit (Cortex Code plugin)", "#E8F0FE", "#F7FAFF"),
    "C": (940, "Snowflake Horizon Context (target)", "#E0F4FB", "#F5FBFE"),
    "D": (1400, "Governed data flow (demo)", "#E8F5E9", "#F7FCF7"),
}
ROW_Y = [180, 330, 480, 630, 780, 930]
SW, SH, CW = 300, 90, 380

TEXT = {
    "A": ["<b>Catalog</b><br>S3, Snowflake, Power BI assets; tags, descriptions, owners",
          "<b>Glossary</b><br>Business Terms, KPIs, Business Dimensions, Code Sets",
          "<b>Privacy and Protect</b><br>Data Categories, PII, Policies, Standards, GDPR/CCPA",
          "<b>Data quality</b><br>DQ Rules, DQ Metrics, Data Contracts",
          "<b>Data products and AI</b><br>Data Products, AI Use Cases",
          "<b>Lineage</b><br>S3 fields to columns to views to Power BI (column level)"],
    "B": ["<b>collibra-assess</b><br>REST 2.0 export to inventory.json + fit/gap report",
          "<b>mapping.yaml</b><br>tags, owner roles, contacts, glossary domains, DQ rules",
          "<b>generate_sql.py</b><br>APPLY_*.sql files, dry-run by default, peer review",
          "<b>apply_migration.py</b><br>gated steps: glossary approve, policies, listing",
          "<b>push_openlineage.py</b><br>PAT to /api/v2/lineage/external-lineage",
          "<b>migration-reconcile</b><br>tags, policies, DMFs, glossary, lineage vs inventory"],
    "C": ["<b>Tags, comments, ownership</b><br>object tags, COMMENT ON, role owners, contacts",
          "<b>Business Glossary (PrPr)</b><br>terms, metrics, semantic view, reference tables",
          "<b>Runtime policies</b><br>tag-based masking, row access, PRIVACY_CATEGORY tags",
          "<b>Data quality</b><br>DMFs with expectations, freshness, schedules",
          "<b>Products and AI</b><br>internal Marketplace listing, Model Registry tags",
          "<b>Unified lineage</b><br>native ACCESS_HISTORY + OpenLineage + BI connectors"],
    "D": ["<b>S3</b><br>orders.parquet (raw landing)",
          "<b>STAGING_ORDERS</b><br>COPY INTO from S3",
          "<b>CURATED_ORDERS</b><br>certified, PII masked by policy",
          "<b>V_ORDER_METRICS_GOVERNED</b><br>secure consumption view",
          "<b>Power BI + Cortex Agents</b><br>same policies for every consumer",
          "<b>Horizon Power BI connector</b><br>harvests BI lineage"],
}

shapes = [{
    "id": "title", "type": "text",
    "boundingBox": {"x": 20, "y": 10, "w": 1760, "h": 50},
    "text": "<p style=\"font-size:20px\"><b>Collibra to Snowflake Horizon Context: migration architecture</b></p>",
}]
for col, (cx, title, sfill, cfill) in COLS.items():
    shapes.append({
        "id": f"cont{col}", "type": "rectangleContainer",
        "boundingBox": {"x": cx, "y": 110, "w": CW, "h": 960},
        "containerTitle": {"text": title},
        "assistedLayout": False,
        "style": {"fill": {"type": "color", "color": cfill},
                  "stroke": {"color": "#29B5E8" if col == "C" else "#9CA3AF", "width": 2, "style": "solid"}},
    })
for col, (cx, _, sfill, _) in COLS.items():
    for i, t in enumerate(TEXT[col]):
        shapes.append({
            "id": f"{col}{i+1}", "type": "rectangle",
            "boundingBox": {"x": cx + 40, "y": ROW_Y[i], "w": SW, "h": SH},
            "text": t,
            "style": {"fill": {"type": "color", "color": sfill},
                      "stroke": {"color": "#6B7280", "width": 1, "style": "solid"}},
        })


def line(lid, a, b, pa, pb, label=None, dashed=False):
    l = {"id": lid, "lineType": "straight",
         "endpoint1": {"type": "shapeEndpoint", "style": "none", "shapeId": a, "position": pa},
         "endpoint2": {"type": "shapeEndpoint", "style": "arrow", "shapeId": b, "position": pb},
         "stroke": {"color": "#374151", "width": 2, "style": "dashed" if dashed else "solid"}}
    if label:
        l["text"] = [{"text": label, "position": 0.5, "side": "top"}]
    return l


R, L, T, Bm = {"x": 1, "y": 0.5}, {"x": 0, "y": 0.5}, {"x": 0.5, "y": 0}, {"x": 0.5, "y": 1}
lines = [line("l_export", "A1", "B1", R, L)]
for col in "BD":
    for i in range(1, 6):
        if col == "D" and i == 5:
            continue
        lines.append(line(f"l_{col}{i}", f"{col}{i}", f"{col}{i+1}", Bm, T))
lines.append(line("l_D5D6", "D5", "D6", Bm, T))
for i in range(1, 6):
    lines.append(line(f"l_apply_C{i}", "B4", f"C{i}", R, L))
lines.append(line("l_ol", "B5", "C6", R, L))
lines.append(line("l_conn", "D6", "C6", L, R))
lines.append(line("l_enforce", "C3", "D3", R, L, label="enforces", dashed=True))
# every Collibra capability feeds the export
for i in range(2, 7):
    lines.append(line(f"l_src{i}", f"A{i}", "B1", R, {"x": 0, "y": 0.5}))

doc = {"version": 1, "pages": [{"id": "page1", "title": "Migration architecture", "shapes": shapes, "lines": lines}]}
print(json.dumps(doc, separators=(",", ":")))
