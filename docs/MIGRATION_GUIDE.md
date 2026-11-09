# Collibra to Snowflake Horizon Context: Migration Guide

**Audience:** Data governance, platform, and security teams moving catalog and governance metadata from Collibra into Snowflake Horizon.
**Kit:** `collibra-to-horizon-context` (Cortex Code plugin + Python scripts + generated SQL)
**Companion documents:** [`CAPABILITY_MAP.md`](CAPABILITY_MAP.md) (21-row fit/gap map), [`../config/mapping.example.yaml`](../config/mapping.example.yaml) (mapping template), [`../demo/POWER_BI.md`](../demo/POWER_BI.md) (BI connector setup)
**Architecture diagram:** [Lucidchart: Collibra to Horizon Context migration](https://lucid.app/lucidchart/74662339-83d9-4c75-8be7-02b653d0b413/view)

> Some targets in this guide are preview features: Business Glossary / Business Ontology and Horizon Context. Confirm enablement with your Snowflake account team before planning dates. No GA dates are committed.

---

## 1. Executive summary

This kit moves a Collibra community into Snowflake as native, enforceable governance objects:

- tags
- comments
- role ownership
- contacts
- classification
- masking and row access policies
- reference data
- semantic views
- Business Glossary terms
- Data Metric Functions
- an internal Marketplace listing
- lineage, including column level

The kit runs in four steps:

1. Export the community through the Collibra REST API.
2. Generate reviewable SQL from a single mapping file.
3. Apply the SQL in gated steps. The default is a dry run.
4. Reconcile the result against the export.

The kit is built for practitioners: everything runs from scripts, and every Snowflake statement is visible before it runs.

**What changes for the customer.** Collibra models governance as assets, relations and workflows in a separate catalog. Collibra Protect pushes access policies down to Snowflake for enforcement. After migration:

- **Policies are authored in Snowflake.** Masking, row access and projection policies live next to the data. Tag-based policies cover new columns as soon as they are tagged.
- **Every caller is covered.** Policies are evaluated at query time for SQL clients, BI tools, Cortex, and AI agents.
- **Business context is served to AI.** Glossary terms, semantic views and descriptions are delivered to Cortex as context for that same data.

**What does not change, or is a gap.**
- **Connector breadth.** Collibra has 80+ connectors; Horizon has fewer native metadata connectors (section 8.4). The kit covers the difference with OpenLineage pushes, but customers with a long tail of sources should plan for it.
- **Workflows.** These do not migrate and need a redesign (section 10).
- **Social metadata.** Ratings and comments do not migrate.

### 1.1 What migrates well

| Collibra metadata | Horizon target | Fit |
|---|---|---|
| Tags, custom attributes | Object tags with `ALLOWED_VALUES` | Full |
| Descriptions / definitions | `COMMENT ON` table, view, column | Full |
| Owner | Role `OWNERSHIP` | Full |
| Steward, Custodian, approver | `CONTACT` objects (`STEWARD`, `SUPPORT`, `ACCESS_APPROVAL`) | Full |
| Data Categories | `PRIVACY_CATEGORY` / `SEMANTIC_CATEGORY` system tags | Full |
| Protect masking / row filters | Tag-based masking, row access policies | Full |
| Business Terms, synonyms, relations | Business Glossary (preview) | Full (preview) |
| KPIs, Business Dimensions | Semantic view metrics / dimensions | Full |
| Lineage incl. column level | `ACCESS_HISTORY` + OpenLineage external lineage + connectors | Full |
| DQ rules | DMFs with expectations | Partial |
| Reference data | `REF_` tables + allowed-value tags | Partial |
| Data Products | Internal Marketplace listings | Partial |
| Domains hierarchy | Tags + glossary domain | Partial |
| Workflows, ratings, comments | Redesign / not migrated | Gap |

See [`CAPABILITY_MAP.md`](CAPABILITY_MAP.md) for all 21 capabilities.

---

## 2. Recommended approach: seven phases

```
Discover -> Design -> Build -> Apply -> Lineage -> Reconcile -> Operate
```

| Phase | Customer action | Kit artifact | Skill |
|---|---|---|---|
| 1. Discover | Export one community; review counts and fit per capability | `scripts/collibra_export.py` -> `exports/inventory.json`, `exports/assessment.md` | `$collibra-assess` |
| 2. Design | Map tag keys, owners -> roles, people -> contacts, statuses, DQ dimensions, policies | `config/mapping.yaml` (from `mapping.example.yaml`) | `$collibra-migrate` |
| 3. Build | Generate SQL; peer-review in change control | `scripts/generate_sql.py` -> `generated/APPLY_*.sql` | `$collibra-migrate` |
| 4. Apply | Dry run, then apply in gated steps (policies, glossary approval, listing are opt-in) | `scripts/apply_migration.py` | `$collibra-glossary`, `$collibra-protect`, `$collibra-quality`, `$collibra-products` |
| 5. Lineage | Run the pipeline (native lineage), push external lineage, connect BI tools | `scripts/push_openlineage.py`, Horizon connectors | `$collibra-lineage` |
| 6. Reconcile | Compare applied metadata with the export; fix gaps; sign off | `scripts/reconcile.py` | `$migration-reconcile` |
| 7. Operate | Move authoring to Snowflake, configure connectors, redesign workflows, retire Collibra scope | Section 10 | - |

Migrate in waves, one community or subject area at a time. Each wave reuses the same mapping file, extended with new keys.

---

## 3. Architecture

The full diagram is in [Lucidchart](https://lucid.app/lucidchart/74662339-83d9-4c75-8be7-02b653d0b413/view). Summary:

```mermaid
flowchart LR
    subgraph Collibra["Collibra (source)"]
        CA["Assets, attributes, tags"]
        CR["Relations, responsibilities"]
        CP["Protect policies, DQ rules"]
    end

    subgraph Kit["Migration kit (local)"]
        EXP["collibra_export.py"]
        INV["exports/inventory.json + assessment.md"]
        MAP["config/mapping.yaml"]
        GEN["generate_sql.py"]
        SQL["generated/APPLY_*.sql"]
        APP["apply_migration.py (dry-run default)"]
        OL["push_openlineage.py"]
        REC["reconcile.py"]
    end

    subgraph Snowflake["Snowflake Horizon (target)"]
        GOV["Tags, comments, ownership, contacts"]
        POL["Masking, row access, projection policies"]
        GLO["Business Glossary + semantic view"]
        DQ["Data Metric Functions"]
        MKT["Internal Marketplace listing"]
        LIN["Lineage: ACCESS_HISTORY + external lineage"]
    end

    BI["Power BI (Horizon connector)"]

    CA --> EXP
    CR --> EXP
    CP --> EXP
    EXP --> INV
    INV --> GEN
    MAP --> GEN
    GEN --> SQL
    SQL --> APP
    APP --> GOV
    APP --> POL
    APP --> GLO
    APP --> DQ
    APP --> MKT
    INV --> OL
    OL -->|"OpenLineage REST"| LIN
    BI -->|"metadata connector"| LIN
    GOV --> REC
    LIN --> REC
    INV --> REC
```

**Design principles**

- **Catalog-neutral inventory.** The export format does not depend on Collibra, so the generator and reconciler can be reused with other catalog exporters.
- **One mapping file.** Every Snowflake name the kit creates or checks is defined in `config/mapping.yaml`.
- **Generated SQL is the change record.** It is reviewed before anything runs.
- **Gated by default.** `apply_migration.py` is a dry run unless `--apply` is passed.
  - Policies, glossary approval and listing publication each need their own flag.
- **Native first.** Snowflake-to-Snowflake lineage comes from `ACCESS_HISTORY`. BI lineage comes from Horizon connectors where they exist. The kit pushes only what Snowflake cannot observe.

---

## 4. Reference demo environment

The kit ships with an end-to-end demo that shows every capability on a small, realistic pipeline. Customers skip the seeding step because their Collibra already holds the metadata.

| Component | Value |
|---|---|
| Collibra tenant | `snowflake.collibra.com` |
| Collibra community | `Horizon Migration Demo`: 98 assets, 27 asset types, 162 relations |
| Snowflake account | `FZB62295` |
| Data schema | `DEMO.COLLIBRA_MIGRATION_DEMO` |
| Governance schema | `DEMO.COLLIBRA_GOVERNANCE` (tags, policies, contacts, DMFs) |
| Roles | `COLLIBRA_MIG_ADMIN` (owner), `COLLIBRA_MIG_GOVERNANCE` (stewardship, unmasked), `COLLIBRA_MIG_ANALYST` (masked, EMEA only) |
| Raw file | `s3://iceberg-curated-blog-data-alapaty/collibra_migration/raw/orders/orders.parquet` (2,000 rows) |

**Pipeline**

```
S3 orders.parquet -> STAGING_ORDERS -> CURATED_ORDERS -> V_ORDER_METRICS -> V_ORDER_METRICS_GOVERNED -> Power BI
```

`sql/01_demo_setup.sql` creates these objects **without** any governance metadata: no tags, comments, owners, policies, or DMFs. All governance comes from Collibra through the kit. That way the demo proves the migration rather than a pre-built target.

**Collibra content** (`demo/collibra_seed.yaml`, seeded by `scripts/seed_collibra_demo.py`):

- **Physical assets:**
  - S3 file system, bucket, directory, file and fields
  - Snowflake database, schema, tables, views and columns
  - Power BI workspace, semantic model and report
- **Column-level lineage** across all four pipeline hops, plus two Power BI hops.
- **Glossary:** 6 Business Terms plus 2 synonym terms (Accepted / Candidate / Obsolete), 3 KPIs, and 3 Business Dimensions.
- **Reference data:** 2 code sets, 8 code values.
- **Data quality:** 6 DQ rules with latest-result metrics, and 1 data contract.
- **Products, policies and AI:**
  - 1 Data Product
  - 2 Protect-style policies (masking and row filter)
  - 1 standard and 2 regulations (GDPR, CCPA)
  - 1 AI use case

---

## 5. Prerequisites

| Item | Requirement |
|---|---|
| Collibra | REST 2.0 access. Read on the community for export. Seeding (demo only) also needs create rights. |
| Snowflake role | Can create tags, policies, contacts, DMFs and semantic views in the governance schema; can `GRANT OWNERSHIP` on target objects. |
| Lineage | `GRANT INGEST LINEAGE ON ACCOUNT TO ROLE <role>`, plus a PAT or key pair for that role. |
| Listings (optional) | Privileges to create a share and an organization listing. |
| Preview features | Business Glossary and Horizon Context enabled on the account (confirm with your account team). |
| Local | Python 3.11+, `pip install -r requirements.txt`, a Snowflake connection in `~/.snowflake/connections.toml`, Cortex Code. |

**Credentials.** Never store credentials in the repo or in `mapping.yaml`.

- **Collibra password:** store it in the macOS Keychain:
  ```bash
  security add-generic-password -U -a <collibra_user> -s collibra-snowflake -w
  ```
  Alternatively, set `COLLIBRA_PASSWORD` in the environment.
- **Snowflake PAT for lineage:** store it in the Keychain under service `snowflake-pat-collibra-mig`, with the account set in `lineage.pat_keychain_account`.

---

## 6. Mapping reference

`config/mapping.example.yaml` documents every key inline. The important decisions are below.

### 6.1 Object model

| Collibra | Snowflake | Mapping key |
|---|---|---|
| Tag `key:value` | `<gov>.<TAG> = UPPER(value)` with `ALLOWED_VALUES` | `tags.key_map` |
| Tag without value (e.g. `pii`) | Fixed tag/value (`CONTAINS_PII = 'TRUE'`) | `tags.flag_map` |
| Attribute (Security Classification, PII, Certified) | Tag | `attribute_tags` |
| Asset status | `COLLIBRA_STATUS` tag | `tags.status_tag` |
| Description attribute | `COMMENT ON` | `descriptions` |
| Owner (user or group) | Role with `OWNERSHIP` | `owners.roles` |
| Steward / Custodian / Owner (people) | `CONTACT` with purpose | `contacts` |
| Domain | `COLLIBRA_DOMAIN` tag | `domains.tag` |
| Data Category | `SNOWFLAKE.CORE.PRIVACY_CATEGORY` + `DATA_CATEGORY` tag | `classification` |
| Protect masking policy | Tag-based masking policy on `CONTAINS_PII` | `policies.masking` |
| Protect row filter | Row access policy + entitlements table | `policies.row_access` |
| Regulation / Policy relations | `REGULATION`, `GOVERNANCE_POLICY` tags | `policies.regulation_tag`, `policies.policy_tag` |
| Business Term / KPI / Dimension | Glossary `TERM` / `METRIC` | `glossary.kinds` |
| KPI + Business Dimension | Semantic view metric / dimension | `glossary.semantic_view` |
| Code Set / Code Value | `REF_<CODESET>` table + `<CODESET>_CODE` tag | `reference_data` |
| DQ rule (by Finding Type) | DMF + `EXPECTATION` | `data_quality.dimension_map` |
| Data Contract | DMFs + contacts + `DATA_CONTRACT` tag | `data_quality.contract_tag` |
| Data Product | `DATA_PRODUCT` tag + organization listing | `data_products` |
| AI Use Case | `AI_USE_CASE` tag | `ai.use_case_tag` |

### 6.2 Glossary status handling

| Collibra status (demo operating model) | Kit action |
|---|---|
| Accepted / Approved | Created, then approved **by fully qualified name** |
| Candidate | Created as draft; remains in the steward review queue |
| Obsolete | Approved, then marked deprecated; not served to Cortex |

The kit never calls `SYSTEM$APPROVE_ALL_GLOSSARY_*` without arguments, because that call approves the entire account-wide review queue, including items that have nothing to do with the migration. Status names vary by operating model; map yours in `glossary.status_actions`.

### 6.3 Data quality mapping

| Collibra Finding Type | DMF | Default expectation |
|---|---|---|
| Completeness | `SNOWFLAKE.CORE.NULL_COUNT` | `VALUE = 0` |
| Uniqueness | `SNOWFLAKE.CORE.DUPLICATE_COUNT` | `VALUE = 0` |
| Timeliness | `SNOWFLAKE.CORE.FRESHNESS` | `VALUE <= 86400` |
| Volume | `SNOWFLAKE.CORE.ROW_COUNT` (table level) | `VALUE > 0` |
| Validity | Custom DMF: % of rows passing the Collibra predicate | `>=` Collibra threshold |

Adaptive (ML) rules have no direct equivalent. Re-create them as explicit expectations.

### 6.4 Generated files

| File | Content | Gate |
|---|---|---|
| `APPLY_02` | Tag creation with `ALLOWED_VALUES`; tag assignments | - |
| `APPLY_03` | Comments | - |
| `APPLY_04` | `GRANT OWNERSHIP ... COPY CURRENT GRANTS` | - |
| `APPLY_05` | Contacts and purposes | - |
| `APPLY_06` | Privacy / semantic category tags, `DATA_CATEGORY` | - |
| `APPLY_07` | Reference data tables and allowed-value tags | - |
| `APPLY_08` | Semantic view | - |
| `APPLY_09` | Glossary domain, terms, metrics | `--approve-glossary` for approvals |
| `APPLY_10` | DMFs, expectations, schedules | - |
| `APPLY_11` | Masking, row access, projection policies | `--with-policies` |
| `APPLY_12` | Glossary relationships and representations | - |
| `APPLY_13` | Share and organization listing | `--with-listing` |

---

## 7. Runbook

All commands run from the repository root. Snowflake and Collibra changes happen only where noted.

### 7.0 Install

```bash
# Private repository; requires access
cortex plugin install https://github.com/sfc-gh-palapaty/collibra-to-horizon-context
# or from a local checkout
cortex plugin install <local dir>
pip install -r requirements.txt
```

Skills: `$collibra-assess`, `$collibra-migrate`, `$collibra-glossary`, `$collibra-protect`, `$collibra-quality`, `$collibra-products`, `$collibra-lineage`, `$migration-reconcile`. Each skill wraps the scripts below and stops for confirmation before any step that changes Snowflake.

### 7.1 Demo only: build the source environment

```bash
snow sql -f sql/01_demo_setup.sql                 # Snowflake objects, no governance metadata
python3 scripts/upload_raw_to_s3.py               # land orders.parquet in S3
python3 scripts/seed_collibra_demo.py --dry-run   # show the Collibra plan
python3 scripts/seed_collibra_demo.py             # seed the community (idempotent)
```

Customers skip this step.

**Repeat demos.** `python3 scripts/demo_reset.py --apply` returns the account to the state after
`sql/01_demo_setup.sql`. The data objects and their native lineage stay; Collibra is not touched. The procedure is
in [`FIELD_DEMO.md`](FIELD_DEMO.md).

### 7.2 Discover

```bash
python3 scripts/collibra_export.py --community "<YOUR_COMMUNITY_NAME>"
```

The export is read-only in Collibra. It writes:

- `exports/inventory.json`: assets with attributes, tags, status and responsibilities, plus relations.
- `exports/assessment.md`: counts per capability row, statuses, relation roles, and any unmapped asset types.

Review `assessment.md` with the governance owner before you design the mapping. Every unmapped asset type needs a decision.

### 7.3 Design

```bash
cp config/mapping.example.yaml config/mapping.yaml
```

Replace every placeholder. Pay particular attention to these keys:

- `owners.roles`
- `contacts.people`
- `glossary.status_actions`
- `policies.*.unmasked_roles` / `exempt_roles`
- `lineage.skip_bi_tools_with_connector`

### 7.4 Build

```bash
python3 scripts/generate_sql.py --mapping config/mapping.yaml --inventory exports/inventory.json --out generated/
```

Check `generated/APPLY_*.sql` into change control and have it reviewed. The generator reports unmapped owners, tag values, and statuses rather than guessing.

### 7.5 Apply

```bash
python3 scripts/apply_migration.py                       # dry run: prints every statement, changes nothing
python3 scripts/apply_migration.py --only 02,03          # dry run of selected files
python3 scripts/apply_migration.py --only 02,03 --apply  # apply tags and comments
python3 scripts/apply_migration.py --apply               # apply all ungated files
python3 scripts/apply_migration.py --apply --with-policies      # also apply APPLY_11
python3 scripts/apply_migration.py --apply --approve-glossary   # also approve glossary items by FQN
python3 scripts/apply_migration.py --apply --with-listing       # also publish APPLY_13
```

Recommended order:

1. Tags, comments, ownership, contacts, classification.
2. Reference data, semantic view, glossary (draft).
3. DMFs.
4. Policies, after a security review.
5. Glossary approval, after steward review.
6. Listing.

### 7.6 Lineage

1. **Native.** Run the pipeline (COPY, CTAS, views) under normal operation. `ACCESS_HISTORY` records the Snowflake-to-Snowflake edges. They can take a few hours to appear.
2. **External.**
   ```bash
   python3 scripts/push_openlineage.py --dry-run   # print OpenLineage events
   python3 scripts/push_openlineage.py             # POST to the external lineage endpoint
   python3 scripts/push_openlineage.py --delete    # remove the kit's external edges
   ```
3. **BI.** Configure the Horizon metadata connector for each BI tool it covers. For Power BI, see `demo/POWER_BI.md`. Do not replay Collibra BI lineage for these tools.

### 7.7 Reconcile

```bash
python3 scripts/reconcile.py
```

Compares the export against the following in Snowflake:

- tag references
- comments
- owners
- contacts
- policy references
- DMF references
- glossary items
- lineage

Writes a pass/fail report per capability. Investigate every failure before sign-off.

---

## 8. Lineage details

### 8.1 Three sources of lineage

| Source | Covers | Mechanism |
|---|---|---|
| Native | Snowflake to Snowflake, column level | `ACCESS_HISTORY`, captured when queries run |
| External Lineage API | External to Snowflake, external to external, column level | OpenLineage `COMPLETE` events from `push_openlineage.py` |
| Horizon connectors | BI tools and databases with a native connector | Connector sync from Snowsight |

### 8.2 External Lineage API: verified behavior

- **Endpoint.** `POST https://<account>.snowflakecomputing.com/api/v2/lineage/external-lineage` with OpenLineage `COMPLETE` run events.
- **Authentication.** A PAT or key pair for a role with `INGEST LINEAGE`.
- **External to external.** Supported: verified HTTP 200 on the reference account. Multi-hop external chains, such as S3 to an external transformation to a file, can be represented as they appear in Collibra.
- **Column level.** The OpenLineage `columnLineage` facet is supported on a best-effort basis.
- **Object visibility.** Every Snowflake object an event references must exist and be visible to the request's default role. Otherwise the **whole event** is rejected with HTTP 400 / error `394919`. Run lineage after the objects exist and after ownership changes.
- **Limits.**
  - 20,000 external edges per account.
  - 15,000 edges per event.
  - `push_openlineage.py` batches against both limits.
- **Recreated objects.** Edges into a Snowflake object break when that object is recreated (`CREATE OR REPLACE`). Re-push after you rebuild objects.
- **Verification.** On the reference account the retrieve endpoint (`:get`) rejected external anchors (`394916`). Verify with `SNOWFLAKE.CORE.GET_LINEAGE` instead (section 12).

### 8.3 What the kit pushes and skips

| Collibra lineage | Pushed? | Reason |
|---|---|---|
| S3 file / field -> Snowflake table / column | Yes | Snowflake cannot observe the source side |
| External -> external | Yes | Supported by the API |
| Snowflake -> Snowflake | No (`push_snowflake_to_snowflake: false`) | Rebuilt natively; pushing would duplicate edges |
| Snowflake -> BI tool with a Horizon connector | No (`skip_bi_tools_with_connector`) | Harvested by the connector |
| Snowflake -> BI tool without a connector | Yes | No other source |

### 8.4 Connector coverage

Collibra offers 80+ connectors. Horizon has fewer native metadata connectors:

- **BI:** QuickSight, Hex, Looker, Metabase, Power BI, Omni, Sigma, Tableau, ThoughtSpot
- **Databases:** Redshift, BigQuery, Databricks, Db2, MySQL, Oracle, PostgreSQL, SQL Server
- **Transformation:** dbt

For other systems, keep lineage current with OpenLineage events from the orchestrator or from `push_openlineage.py`. Account for this gap in the migration scope.

---

## 9. Findings

### 9.1 Collibra-side

1. **Seeding uses core REST 2.0, not the async Import API.** Synchronous calls make each step debuggable. Attributes, tags and relations are written with `PUT`, which replaces values per type, so re-running converges instead of duplicating.
2. **Data Product creation triggers an onboarding workflow.** The workflow needs a Business Steward responsibility on the community. Without one, asset creation is rejected. Assign community-level stewardship before you create Data Products.
3. **DQ "Rule Type" is an engine picklist** (Custom Rule, Adaptive Rule, ...). The DQ dimension belongs in "Finding Type". The kit reads the dimension from Finding Type.
4. **Business Term statuses depend on the operating model.** In the demo tenant they are Accepted / Candidate / Obsolete, not Approved / Draft. Map statuses explicitly.
5. **Many relation types are defined on abstract parent types** (Data Asset, Business Asset, the root Asset). Resolve relation types through the asset type hierarchy; matching on the concrete type misses them. Both the exporter and the seeder resolve them this way.
6. **Large communities.** The exporter makes per-asset REST calls. For very large scopes, use the Collibra Output Module instead; the inventory format stays the same.

### 9.2 Snowflake-side

1. **Ownership is role-based.** People-level ownership moves to contacts. Decide on owner roles in phase 2, not during apply.
2. **Prefer tag-based masking** over attaching policies column by column. Columns tagged later inherit the policy, so classification and protection stay linked.
3. **Policies affect every caller immediately**, including BI and AI agents. Test with the restricted role (section 12) before applying them in production.
4. **Approve the glossary by FQN only.** The no-argument approve-all calls affect the whole account queue.
5. **Run lineage last** in each wave. Object recreation and ownership changes can invalidate or reject edges.

---

## 10. Operate: workflow redesign

Collibra workflows do not migrate. Replace them with these patterns:

| Collibra workflow | Snowflake pattern |
|---|---|
| Term approval / certification | Glossary draft -> steward review -> approve by FQN; `CERTIFICATION_STATUS` tag |
| Access request | Internal Marketplace listing with request approval by the approver contact |
| Data Product onboarding | Listing creation checklist (owner role, contacts, DMFs, contract tag) enforced in CI |
| Issue / DQ breach handling | DMF expectation failures -> alert -> Task / ticketing integration |
| Custom forms | Streamlit in Snowflake app writing to a governance table, processed by Tasks |

After each wave:

1. Make Snowflake the authoring system for the migrated scope.
2. Freeze the corresponding Collibra domains to read-only.
3. Retire them on the agreed date.

---

## 11. Results

Reference run against the demo (Snowflake account FZB62295, Collibra community "Horizon Migration Demo": 98 assets,
162 relations), 2026-10-23. Produced by `scripts/reconcile.py`, which computes the expected values from the Collibra
export with the same logic that generated the SQL, then reads the live state back from Snowflake.
Re-run it for each wave; it writes `exports/reconcile_report.md` and exits non-zero on any mismatch.

| Capability | Collibra (expected) | Snowflake (live) | Status |
|---|---|---|---|
| Tags, attributes, domains, statuses -> object tags | 47 assignments | 47 | PASS |
| Descriptions -> object and column comments | 35 | 35 | PASS |
| Owner responsibility -> role ownership | 4 objects | 4 | PASS |
| Stewardship responsibilities -> contacts (STEWARD / SUPPORT / ACCESS_APPROVAL) | 10 | 10 | PASS |
| Data Categories -> `SNOWFLAKE.CORE.PRIVACY_CATEGORY` | 4 columns | 4 | PASS |
| Code Sets -> reference tables | 8 code values | 8 | PASS |
| KPIs -> semantic view metrics | 3 | 3 | PASS |
| Business Dimensions / Terms -> semantic view dimensions (with synonyms) | 5 | 5 | PASS |
| Accepted terms and KPIs -> approved glossary terms | 7 | 7 | PASS |
| Candidate assets -> draft glossary terms (steward review queue) | 10 | 10 | PASS |
| Obsolete terms -> retired | 1 | 1 | PASS |
| Term relations -> glossary relationships | 2 | 2 | PASS |
| Term "represents" -> active asset associations | 12 | 12 | PASS |
| Candidate term "represents" -> draft associations | 19 | 19 | PASS |
| DQ rules -> DMFs with expectations (schedule started) | 6 | 6 | PASS |
| Protect masking -> tag-based masking on PII columns | 4 columns | 4 | PASS |
| Protect row filter -> row access policy | 1 | 1 | PASS |
| Functional: analyst role sees only its entitled region | EMEA | EMEA only, 500 of 2,000 rows | PASS |
| Functional: analyst role sees PII masked | 0 unmasked | 0 unmasked | PASS |
| Cross-platform lineage (OpenLineage object edges: S3 -> Snowflake -> Power BI) | 3 | 3 | PASS |
| Cross-platform column lineage (S3 parquet field -> Snowflake column) | 9 | 9 | PASS |
| Snowflake-internal hops (native lineage, not pushed) | 3 | 3 | PASS |
| Data Product -> organization listing | 1 | 1 (PUBLISHED) | PASS |

Issues found and fixed during the reference run (all are handled by the kit now):

- `COMMENT ON COLUMN` fails on views; view columns use `ALTER VIEW ... ALTER COLUMN ... COMMENT`.
- Collibra rich-text attributes are HTML-escaped (`&gt;`); the generator unescapes and strips tags.
- Semantic view entity and metric names resolve in upper case when glossary associations reference them.
- An organization listing with `access_regions: ALL` requires auto-fulfillment; the demo targets the provider's region.
- `SYSTEM$DRAFT_GLOSSARY_ASSET` is not idempotent. `apply_migration.py` skips drafts that are already pending, and
  `scripts/glossary_util.py` removes duplicates within the migration's glossary domain only.
- `SYSTEM$GET_LINEAGE` shows the S3 file twice upstream of `STAGING_ORDERS`: as the native stage node and as the
  OpenLineage external node. Only the external node carries column lineage to the parquet fields.
- A DMF runs as the owner of the table it is attached to. After APPLY_04 moves ownership to the owner role, custom
  DMFs without USAGE for that role are suspended (`SUSPENDED_DATA_METRIC_FUNCTION_DOES_NOT_EXIST_OR_NOT_AUTHORIZED`).
  APPLY_10 now grants USAGE on each custom DMF to the table's owner role, and reconcile counts only DMFs whose
  schedule status is `STARTED`.

Re-verified 2026-11-09 after `demo_reset.py` from the reset state: 13 apply steps with 0 failed statements, 3/3
lineage events, 23/23 PASS. Generate, apply, lineage push and reconcile took 154 seconds.

---

## 12. Verification queries

Replace `<DB>`, `<SCHEMA>` and `<GOV>` with your values. In the demo these are `DEMO`, `COLLIBRA_MIGRATION_DEMO`, and `COLLIBRA_GOVERNANCE`.

```sql
-- Objects, owners, comments
SELECT table_name, table_type, table_owner, comment
FROM <DB>.INFORMATION_SCHEMA.TABLES
WHERE table_schema = '<SCHEMA>'
ORDER BY table_type, table_name;

-- Column comments
SELECT table_name, column_name, comment
FROM <DB>.INFORMATION_SCHEMA.COLUMNS
WHERE table_schema = '<SCHEMA>' AND comment IS NOT NULL
ORDER BY table_name, ordinal_position;

-- Object tags
SELECT tag_name, tag_value, level
FROM TABLE(<DB>.INFORMATION_SCHEMA.TAG_REFERENCES('<DB>.<SCHEMA>.CURATED_ORDERS', 'TABLE'));

-- Column tags, including PRIVACY_CATEGORY / SEMANTIC_CATEGORY
SELECT column_name, tag_database, tag_schema, tag_name, tag_value
FROM TABLE(<DB>.INFORMATION_SCHEMA.TAG_REFERENCES_ALL_COLUMNS('<DB>.<SCHEMA>.CURATED_ORDERS', 'TABLE'))
ORDER BY column_name, tag_name;

-- Tags and their allowed values
SHOW TAGS IN SCHEMA <DB>.<GOV>;

-- Contacts
SHOW CONTACTS IN SCHEMA <DB>.<GOV>;

-- Policies attached to a table (direct and tag-based)
SELECT policy_name, policy_kind, ref_column_name, tag_name
FROM TABLE(<DB>.INFORMATION_SCHEMA.POLICY_REFERENCES(
  REF_ENTITY_NAME => '<DB>.<SCHEMA>.CURATED_ORDERS', REF_ENTITY_DOMAIN => 'TABLE'));

-- Policy enforcement as a restricted role (expect masked email/phone, own region only)
USE ROLE <ANALYST_ROLE>;
SELECT region, customer_email, customer_phone, COUNT(*)
FROM <DB>.<SCHEMA>.CURATED_ORDERS
GROUP BY ALL;

-- Reference data
SELECT * FROM <DB>.<SCHEMA>.REF_CUSTOMER_TIER_CODES;

-- Semantic view
SHOW SEMANTIC VIEWS IN SCHEMA <DB>.<SCHEMA>;
DESCRIBE SEMANTIC VIEW <DB>.<SCHEMA>.SV_ORDER_METRICS;

-- DMFs attached to a table
SELECT metric_database_name, metric_schema_name, metric_name, ref_arguments, schedule, schedule_status
FROM TABLE(<DB>.INFORMATION_SCHEMA.DATA_METRIC_FUNCTION_REFERENCES(
  REF_ENTITY_NAME => '<DB>.<SCHEMA>.CURATED_ORDERS', REF_ENTITY_DOMAIN => 'TABLE'));

-- Listing
SHOW LISTINGS LIKE 'ORDER_METRICS';

-- Lineage: upstream of the governed view (native hops + external S3 origin)
SELECT DISTINCT source_object_name, source_object_domain, MIN(distance) AS distance
FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
  '<DB>.<SCHEMA>.V_ORDER_METRICS_GOVERNED', 'VIEW', 'UPSTREAM', 5))
GROUP BY ALL
ORDER BY distance;

-- Lineage: downstream BI nodes (pushed via OpenLineage in the demo; from the Horizon connector when configured)
SELECT DISTINCT target_object_name, target_object_domain, distance
FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
  '<DB>.<SCHEMA>.V_ORDER_METRICS_GOVERNED', 'VIEW', 'DOWNSTREAM', 2));

-- Column-level lineage
SELECT source_object_name, source_column_name, target_object_name, target_column_name, distance
FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
  '<DB>.<SCHEMA>.STAGING_ORDERS.CUSTOMER_EMAIL', 'COLUMN', 'UPSTREAM', 2));
```

Review glossary terms, statuses and the review queue in Snowsight under the Business Glossary. `reconcile.py` also checks them programmatically.

---

## 13. Teardown (demo)

Run these only against the demo scope. Check each target before you drop it.
To remove only the migrated metadata and keep the demo pipeline, use `scripts/demo_reset.py --apply` instead.

```bash
python3 scripts/push_openlineage.py --delete          # remove external edges pushed by the kit
python3 scripts/seed_collibra_demo.py --teardown      # delete the "Horizon Migration Demo" community
```

```sql
-- Listing and share first (a published listing must be unpublished before it can be dropped)
ALTER LISTING IF EXISTS ORDER_METRICS UNPUBLISH;
DROP LISTING IF EXISTS ORDER_METRICS;
DROP SHARE IF EXISTS SH_ORDER_METRICS;
-- Data schema next: removes tag assignments, row access policy references, DMFs, semantic view, reference tables
DROP SCHEMA IF EXISTS DEMO.COLLIBRA_MIGRATION_DEMO;
-- Then governance objects: detach the masking policy from its tag before dropping the schema
ALTER TAG IF EXISTS DEMO.COLLIBRA_GOVERNANCE.CONTAINS_PII UNSET MASKING POLICY DEMO.COLLIBRA_GOVERNANCE.MP_MASK_PII_STRING;
DROP SCHEMA IF EXISTS DEMO.COLLIBRA_GOVERNANCE;
DROP ROLE IF EXISTS COLLIBRA_MIG_ANALYST;
DROP ROLE IF EXISTS COLLIBRA_MIG_GOVERNANCE;
DROP ROLE IF EXISTS COLLIBRA_MIG_ADMIN;
```

Glossary domains and terms created in the preview Business Glossary have to be removed separately, through the glossary UI or API.

---

## 14. Revision history

| Version | Date | Changes |
|---|---|---|
| 1.0 | 2026-10-23 | Initial Collibra edition: 21-capability map, external-to-external lineage, policies, glossary, DMFs, listings |
| 1.1 | 2026-11-09 | Guided `/collibra-start` with resumable progress; `demo_reset.py` and `FIELD_DEMO.md`; custom DMF USAGE fix; reconcile checks DMF schedule status |
