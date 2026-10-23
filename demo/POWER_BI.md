# Power BI setup (manual, ~10 minutes)

The last hop of the demo flow is a Power BI report on `DEMO.COLLIBRA_MIGRATION_DEMO.V_ORDER_METRICS_GOVERNED`.
Snowflake learns about this hop from the **Horizon Power BI metadata connector**, not from Collibra.
The Collibra relation (Power BI Data Model -> view) is only used to reconcile.

## 1. Build the report (Power BI Desktop or Service)
1. Get data -> **Snowflake**. Server: `fzb62295.us-east-1.snowflakecomputing.com`, Warehouse: `HOL_ICE_WH`.
2. Use **DirectQuery**. The connector harvests lineage for both modes, but DirectQuery keeps Snowflake masking and row policies in force at query time.
3. Select `DEMO` > `COLLIBRA_MIGRATION_DEMO` > `V_ORDER_METRICS_GOVERNED`.
4. Build one page, "Order Metrics": revenue by REGION (bar), ORDER_COUNT by CUSTOMER_TIER (column), and REVENUE_BAND as a slicer.
5. Publish to a workspace named **Horizon Migration Demo**. Name the semantic model and the report **Order Metrics**.

## 2. Connect Power BI to Horizon
Snowsight -> Catalog -> **Metadata connectors** (needs `MANAGE METADATA CONNECTORS`) -> Power BI.
Reuse the tenant from the metadata-connectors demo (`SnowflakeComputing.onmicrosoft.com`).
Scope it to the *Horizon Migration Demo* workspace and run an on-demand sync.

## 3. Verify
```sql
SELECT DISTINCT TARGET_OBJECT_NAME, TARGET_OBJECT_DOMAIN, DISTANCE
FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
  'DEMO.COLLIBRA_MIGRATION_DEMO.V_ORDER_METRICS_GOVERNED', 'VIEW', 'DOWNSTREAM', 2));
```
The Power BI semantic model and report should appear as downstream external nodes.

## Customer note
Collibra models BI assets as `Power BI Workspace / Data Model / Report / Table / Column`.
Do **not** replay those as OpenLineage events if a Horizon BI connector covers the tool, or you will get duplicate nodes.
Replay BI lineage over OpenLineage only for tools without a Horizon connector. As of PrPr, the connectors are QuickSight, Hex, Looker, Metabase, Power BI, Omni, Sigma, Tableau and ThoughtSpot.
