# Field demo runbook: Collibra to Horizon Context

**Audience:** Snowflake field engineers presenting the kit on the reference demo (section 4 of
[`MIGRATION_GUIDE.md`](MIGRATION_GUIDE.md)).
**Length:** about 30 minutes. The full apply, lineage push and reconcile take under 3 minutes of runtime.

The demo shows a real before and after: `scripts/demo_reset.py` removes everything the kit applied, so the
audience sees untagged, unowned, unprotected objects turn into governed ones.

---

## 1. Before the demo (day of, 10 minutes)

Run from the demo working directory (the one holding `config/mapping.yaml`; `KIT` is the repo checkout or
`~/.snowflake/cortex/plugins/collibra-to-horizon`).

1. **Check credentials.** The lineage PAT and the AWS session expire.
   ```sql
   SHOW USER PROGRAMMATIC ACCESS TOKENS;   -- COLLIBRA_MIG_LINEAGE must be ACTIVE past the demo date
   ```
   Collibra login: open `https://snowflake.collibra.com` and the "Horizon Migration Demo" community.
2. **Preview the reset.** A dry run prints every statement and changes nothing.
   ```bash
   python3 "$KIT/scripts/demo_reset.py"
   ```
3. **Reset.**
   ```bash
   python3 "$KIT/scripts/demo_reset.py" --apply                  # live export during the demo
   python3 "$KIT/scripts/demo_reset.py" --apply --keep-export    # or: keep inventory.json + assessment.md
   ```
   Expect `failed 0`. Run artifacts move to `archive/reset_<timestamp>/`.
4. **Confirm the starting point.**
   ```bash
   python3 "$KIT/scripts/migration_status.py"    # NEXT: assess
   ```
   ```sql
   SELECT tag_name, tag_value FROM TABLE(DEMO.INFORMATION_SCHEMA.TAG_REFERENCES(
     'DEMO.COLLIBRA_MIGRATION_DEMO.CURATED_ORDERS', 'TABLE'));          -- no rows
   USE ROLE COLLIBRA_MIG_ANALYST;
   SELECT region, customer_email FROM DEMO.COLLIBRA_MIGRATION_DEMO.CURATED_ORDERS LIMIT 5;  -- all regions, raw PII
   USE ROLE ACCOUNTADMIN;
   ```

### What the reset removes and keeps

| Removed (the kit's output) | Kept (from `sql/01_demo_setup.sql`) |
|---|---|
| External lineage edges (S3 -> Snowflake -> Power BI) | Tables and views, with their data |
| Organization listing and share | Native `ACCESS_HISTORY` lineage between them |
| Glossary domain, terms, relationships, associations | Demo roles and their grants |
| Semantic view, `REF_*_CODES` tables | S3 stage, file format |
| Tags, comments, contacts, DMFs, policies on the kept objects | |
| Ownership, returned to ACCOUNTADMIN | |
| Governance schema (tags, policies, contacts, DMFs) | |

The tables and views are not recreated, so Snowflake-to-Snowflake lineage is available immediately after
the re-apply. Collibra is never touched; the community stays as the source.

---

## 2. During the demo

Drive it with `/collibra-start` in Cortex Code from the demo working directory. It shows progress, asks before
each step, and stops for sign-off after it. Script equivalents are listed for each step.

| # | Show | Talking point | Command (what `/collibra-start` runs) |
|---|---|---|---|
| 1 | Collibra community: assets, lineage, Business Terms, Protect policies | This is the customer's governance today | Collibra UI |
| 2 | Assess: `exports/assessment.md` | Fit/gap per capability before any change | `collibra_export.py --community "Horizon Migration Demo"` |
| 3 | `config/mapping.yaml` | One file defines every Snowflake name; owners map to roles, people to contacts | open the file |
| 4 | Dry run, then `generated/APPLY_*.sql` | Every statement is reviewable in change control | `generate_sql.py`, `apply_migration.py` |
| 5 | Apply 01-13 | Gated: policies, glossary approval, listing each need their own flag | `apply_migration.py --apply --with-policies --approve-glossary --with-listing` |
| 6 | Snowsight: `CURATED_ORDERS` tags, contacts, comments; Business Glossary | Collibra metadata is now native, enforceable objects | Snowsight |
| 7 | Lineage push, then Snowsight lineage of `V_ORDER_METRICS_GOVERNED` | S3 parquet columns -> Snowflake -> Power BI, external and native in one graph | `push_openlineage.py` |
| 8 | Analyst role query (below) | The policy is enforced for every caller, including BI and AI | SQL |
| 9 | Reconcile: `exports/reconcile_report.md` | 23/23 PASS, computed from the Collibra export | `reconcile.py` |
| 10 | Cortex Analyst or Snowflake Intelligence on `SV_ORDER_METRICS` | Glossary synonyms and metrics serve as context for AI | ask "total revenue by sales region" |

Step 8 query:

```sql
USE ROLE COLLIBRA_MIG_ANALYST;
SELECT region, customer_email, customer_phone, COUNT(*)
FROM DEMO.COLLIBRA_MIGRATION_DEMO.CURATED_ORDERS
GROUP BY ALL;            -- EMEA only (500 of 2,000 rows), email and phone ***MASKED***
USE ROLE ACCOUNTADMIN;
```

Step 7 lineage check, if Snowsight is slow to refresh:

```sql
SELECT DISTINCT source_object_name, source_object_domain, distance
FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE('DEMO.COLLIBRA_MIGRATION_DEMO.V_ORDER_METRICS_GOVERNED', 'VIEW', 'UPSTREAM', 5))
ORDER BY distance;       -- includes the external S3 orders.parquet node
```

---

## 3. After the demo

Leave the demo fully applied (the state after step 9) so the next presenter can either show the result
directly or reset again. To return the account to its pre-migration state instead:

```bash
python3 "$KIT/scripts/demo_reset.py" --apply
```

---

## 4. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Lineage push `HTTP 401` or an authentication error | PAT expired | Create a new PAT for a role with `INGEST LINEAGE`, update the Keychain entry in `lineage.pat_keychain_*` |
| Lineage push `HTTP 400`, `394919` | An object in the event is not visible to the PAT role | Re-run after APPLY_04 (ownership) or grant the PAT role access |
| Reset `DELETE_GLOSSARY_TERM` fails: "has associations / relationships" | Reset ran without the SQL that created them | `demo_reset.py --apply --generated archive/reset_<ts>/generated` |
| Reconcile DQ row `PARTIAL`, note "not started" | A custom DMF cannot run as the table owner | Regenerate: APPLY_10 grants USAGE on custom DMFs to the owner role |
| Collibra export fails to log in | Keychain entry missing or password changed | `security add-generic-password -U -a phani -s collibra-snowflake -w` |
| Status shows `assess partial` after the export | The mapping was not confirmed | `/collibra-start` records it; or `migration_status.py --mark assess done` |
