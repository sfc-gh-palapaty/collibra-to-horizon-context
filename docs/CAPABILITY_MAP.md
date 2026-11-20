# Capability Map: Collibra -> Snowflake Horizon Catalog

This map lists each Collibra governance capability, the Snowflake Horizon feature it migrates to, the part of the kit that performs the migration, and how complete the migration is. Row numbers match the `Row` column in `exports/assessment.md`, which `scripts/collibra_export.py` generates.

`APPLY_NN` refers to `generated/APPLY_NN_*.sql`. `scripts/generate_sql.py` produces these files from `exports/inventory.json` and `config/mapping.yaml`, and `scripts/apply_migration.py` applies them.

**Fit ratings**

- **Full**: the capability migrates and behaves equivalently in Snowflake.
- **Partial**: the core intent migrates. Some structure or behavior changes, or stays outside Snowflake.
- **Gap**: the capability does not migrate. Either Snowflake already provides it natively or it has to be redesigned.

Some targets are preview features: Business Glossary / Business Ontology and Horizon Context. Confirm enablement with your Snowflake account team.

---

## Full Fit Capabilities

These capabilities migrate and behave equivalently in Snowflake.

| # | Collibra capability | Horizon target | Kit file | Fit |
|---|---|---|---|---|
| 1 | Tags, custom attributes | Object tags with `ALLOWED_VALUES` on tables, views and columns | `APPLY_02`; `tags.key_map`, `tags.flag_map`, `attribute_tags` | Full |
| 2 | Description / Definition attributes | `COMMENT ON` table, view, column | `APPLY_03`; `descriptions` | Full |
| 3 | Owner responsibility | Role ownership via `GRANT OWNERSHIP ... COPY CURRENT GRANTS` | `APPLY_04`; `owners.roles` | Full |
| 4 | Steward / Custodian / SME / approver responsibilities | Snowflake `CONTACT` objects with `STEWARD`, `SUPPORT`, `ACCESS_APPROVAL` purposes | `APPLY_05`; `contacts` | Full |
| 6 | Business Terms, synonyms, term relations, term-to-column links | Business Glossary (Preview) terms, synonyms, relationships, representations | `APPLY_09`, `APPLY_12`; `glossary` | Full (preview) |
| 7 | Asset status / certification | Glossary Draft / Approved / Deprecated; `CERTIFICATION_STATUS` and `COLLIBRA_STATUS` tags | `APPLY_02`, `APPLY_09`; `glossary.status_actions`, `tags.status_tag` | Full |
| 8 | KPIs / Business Dimensions | Semantic view metrics and dimensions; glossary `METRIC` entries bound to the semantic view | `APPLY_08`, `APPLY_09`; `glossary.semantic_view` | Full |
| 10 | Data classification / Data Categories | `SNOWFLAKE.CORE.PRIVACY_CATEGORY` / `SEMANTIC_CATEGORY` tags, `DATA_CATEGORY` tag; custom classifiers | `APPLY_06`; `classification` | Full |
| 11 | Collibra Protect masking / row filters | Tag-based masking policy, row access policy, projection policy | `APPLY_11` (gated: `--with-policies`); `policies` | Full |
| 14 | Data Marketplace / Data Products / access requests | Internal Marketplace organization listing with request approval | `APPLY_13` (gated: `--with-listing`); `data_products` | Full |
| 16 | Diagrams / traceability | Snowsight Catalog lineage graph; `SNOWFLAKE.CORE.GET_LINEAGE` | Native (no migration needed once row 15 is done) | Full |

---

## Partial Fit Capabilities

These capabilities migrate in intent but with structural changes. Each explanation below describes what migrates, what changes, and what the SE should know.

| # | Collibra capability | Horizon target | Kit file | Fit |
|---|---|---|---|---|
| 5 | Communities / Domains hierarchy | `COLLIBRA_DOMAIN` tag, glossary domain, database/schema layout | `APPLY_02`, `APPLY_09`; `domains` | Partial |
| 9 | Reference data code sets / values | `REF_` tables plus tags with `ALLOWED_VALUES` | `APPLY_07`; `reference_data` | Partial |
| 12 | Collibra DQ rules / metrics / thresholds | Data Metric Functions with `EXPECTATION` clauses and schedules | `APPLY_10`; `data_quality` | Partial |
| 13 | Data Contracts | DMF expectations, freshness, contacts, `DATA_CONTRACT` tag | `APPLY_10`, `APPLY_05`, `APPLY_02`; `data_quality.contract_tag` | Partial |
| 17 | AI Governance use cases / models | `AI_USE_CASE` tag; Model Registry tags/comments; lineage to training data | `APPLY_02`; `ai.use_case_tag` | Partial |
| 18 | Policies / Standards / Regulations assets | `REGULATION` and `GOVERNANCE_POLICY` tags; policy comments | `APPLY_02`, `APPLY_11`; `policies.regulation_tag`, `policies.policy_tag` | Partial |
| 19 | Privacy ROPA / processing activities | Tags, classification, Trust Center | `APPLY_02`, `APPLY_06` | Partial |

### Row 5: Communities / Domains hierarchy

**What Collibra has:** a folder tree. Communities contain sub-communities and domains. Domains group assets by type (Physical Data Dictionary, Glossary, Rulebook, etc.). The tree can be arbitrarily deep.

**Example:**
```
Community: "Enterprise Data Governance"
  ├── Domain: "Finance Data Dictionary"     (tables, columns)
  ├── Domain: "Finance Glossary"            (business terms)
  └── Sub-community: "Risk"
        └── Domain: "Risk Data Dictionary"
```

**What migrates:** the domain name becomes a `COLLIBRA_DOMAIN` tag on each object (e.g., `COLLIBRA_DOMAIN = 'Snowflake DEMO'`). Glossary domains map to Horizon glossary domains. The database/schema layout in Snowflake provides a two-level hierarchy.

**What doesn't migrate:** the tree structure, nesting depth, sub-communities, and domain type distinctions (Storage Catalog vs Physical Data Dictionary vs BI Catalog). These are flattened.

**Why Partial:** Snowflake has no arbitrary folder hierarchy for catalog objects. The tag preserves the domain name for search and filtering, but the organizational structure is lost.

---

### Row 9: Reference data code sets / values

**What Collibra has:** Code Sets are governed lists of allowed values. Each code set contains Code Values with attributes (description, sort order, effective dates). A column can have an `allowed value set` relation pointing to a code set, declaring "these are the only valid values for this field."

**Example:**
```
Code Set: "Customer Tier Codes"
  ├── Code Value: PLATINUM  (min lifetime revenue $12,000)
  ├── Code Value: GOLD      (min lifetime revenue $9,000)
  ├── Code Value: SILVER    (min lifetime revenue $6,000)
  └── Code Value: BRONZE    (min lifetime revenue $0)
```

**What migrates:** each code set becomes a reference table (`REF_CUSTOMER_TIER_CODES`, `REF_REGION_CODES`) with the code values as rows. Tags with `ALLOWED_VALUES` can constrain the tag values themselves.

**What doesn't migrate:** the declarative link from a column to its code set. Collibra's `allowed value set` relation has no Snowflake equivalent. The reference table exists but nothing in the catalog says "CUSTOMER_TIER values come from REF_CUSTOMER_TIER_CODES."

**Why Partial:** the data is there but the constraint relationship is lost. You can enforce it with a DMF or a check constraint, but it's not a first-class catalog relationship.

---

### Row 12: Data quality rules / metrics / thresholds

**What Collibra has:** Collibra DQ has four monitor types that contribute to an overall DQ score:

| Collibra monitor | What it does |
|---|---|
| **Behaviors (Adaptive Rules)** | Profiles column-level data to learn "normal" numeric patterns over time. Automatically creates rules that flag values outside learned boundaries. Adapts as data changes, so you don't manually set thresholds. Supports a lookback/replay mode to learn from historical data. Can be retrained when distributions shift. |
| **Rules (Explicit + Rule Discovery)** | Manual rules: simple, complex, or domain-specific SQL expressions. Rule Discovery auto-detects data classes in a column and suggests rules based on the match. Break records are stored for drill-in. |
| **Outliers** | Detects numerical outliers via IQR/box-plot (Q1 - 1.5*IQR to Q3 + 1.5*IQR with configurable sensitivity). Also detects **categorical outliers**: learns which string values are normal (e.g., "NY" is expected, "NYC" is flagged). Supports time-dimension-aware detection and key-column grouping. |
| **Patterns** | Detects format and structural patterns in string data (e.g., phone numbers, codes). |

All four contribute to a composite DQ score per dataset. Collibra's philosophy: profile and auto-discover first, then layer explicit rules on top.

**What migrates to Snowflake:**

| Collibra monitor | Snowflake equivalent | Migration path |
|---|---|---|
| **Explicit rules** | DMFs with `EXPECTATION` clauses | Kit generates automatically (`APPLY_10`) |
| **Rule Discovery** | Cortex Data Quality AI-suggested checks | Not migrated; use the "Generate recommendations" button in Snowsight to get AI-suggested checks on the target tables |
| **Behaviors (Adaptive Rules)** | DMF Anomaly Detection | Not migrated directly. Snowflake's anomaly detection trains on historical DMF outputs (`ROW_COUNT`, `FRESHNESS`) to learn normal behavior and flag anomalies. Requires weeks of DMF history to build. See [anomaly detection docs](https://docs.snowflake.com/en/user-guide/data-quality-anomaly). During the transition, convert critical adaptive rules to explicit DMFs. |
| **Numerical outliers** | Custom DMFs with IQR logic | Not migrated automatically. Write a custom DMF that computes IQR on the target column. Snowflake has no built-in outlier DMF. |
| **Categorical outliers** | No direct equivalent | Collibra's categorical outlier detection (learning normal string distributions, key-column grouping, time-aware detection) has no Snowflake equivalent. Workaround: a custom DMF that checks values against a reference table or a `NOT IN` list. |
| **Patterns** | No direct equivalent | Collibra's automatic format/pattern detection has no Snowflake equivalent. Workaround: custom DMFs with `RLIKE` for known patterns. |
| **Retrain** | Re-run anomaly detection | Snowflake anomaly detection re-learns from new DMF history automatically on each scheduled run. No explicit "retrain" action needed, but it takes time to adapt. |
| **Break records / drill-in** | No direct equivalent | Collibra stores individual breaking records for drill-in. Snowflake DMFs return aggregate counts only. To see breaking records, run the rule as a `SELECT` query with a `WHERE NOT (condition)`. |
| **Composite DQ score** | Custom (the kit builds this) | Collibra rolls up all monitors into one score. Snowflake has no native composite score. The kit creates `DQ_DATASET_SCORES` and `DQ_ATTRIBUTE_SCORES` views with weighted scoring and stamps them as tags. |

**Interim conversion for critical adaptive rules:**

| Collibra adaptive rule | Interim explicit DMF | Long-term Snowflake approach |
|---|---|---|
| "Row volume looks abnormal" | `ROW_COUNT() BETWEEN 8000 AND 15000` | Anomaly detection on `ROW_COUNT` DMF (after history builds) |
| "Discount values look abnormal" | `discount_amount BETWEEN 0 AND 500` | Custom DMF + anomaly detection |
| "Freshness pattern changed" | `FRESHNESS(loaded_at) < 86400` (24 hours) | Anomaly detection on `FRESHNESS` DMF |

**Key details:**
- Data quality monitoring is an **Enterprise Edition** capability
- Scheduled DMF runs use serverless compute and incur Data Quality Monitoring credits; ad-hoc `SELECT` calls run on your warehouse
- Works on standard, dynamic, event, external, and Iceberg tables, as well as views and materialized views (up to 50,000 associations per account)
- Not supported on shares, tags, streams, hybrid tables, or trial/reader accounts

**Why Partial:** explicit rules migrate fully. Behaviors (adaptive rules) have a path through anomaly detection but need history to build. Numerical outliers need custom DMFs. Categorical outliers, pattern detection, break-record drill-in, and the composite score have no native equivalent and require custom builds or workarounds.

---

### Row 13: Data Contracts

**What Collibra has:** a Data Contract asset that bundles a producer commitment: schema stability, freshness SLA, quality thresholds, ownership, and consumers. It's a governed document with approval workflows.

**What migrates:** the contract's quality thresholds become DMF expectations, freshness becomes a `SNOWFLAKE.CORE.FRESHNESS` DMF, contacts carry the producer/consumer ownership, and a `DATA_CONTRACT` tag marks the governed objects.

**What doesn't migrate:** the contract as a single, versioned, approvable document. Snowflake has no native "data contract" object. The pieces (quality, freshness, ownership) are all there, but they're not bundled into one reviewable artifact.

**Why Partial:** the enforcement migrates (DMFs, freshness, ownership). The contract document and its approval workflow do not.

---

### Row 17: AI Governance use cases / models

**What Collibra has:** AI Use Case assets that document an AI/ML initiative: purpose, responsible owner, training data lineage, model registry entries, risk classification.

**What migrates:** the use case name and description become an `AI_USE_CASE` tag on the relevant objects. Model Registry entries can carry tags and comments. Lineage from training data to model is preserved if it flows through Snowflake tables.

**What doesn't migrate:** the structured AI use case document (purpose, risk classification, responsible AI fields). Collibra's AI governance module has dedicated fields for model fairness, explainability and bias tracking that have no Snowflake equivalent.

**Why Partial:** the tag and lineage migrate. The structured AI governance metadata (risk, fairness, bias) does not.

---

### Row 18: Policies / Standards / Regulations assets

**What Collibra has:** Policy assets (e.g., "Mask Customer Contact Information"), Standard assets (e.g., "PII Handling Standard"), and Regulation assets (e.g., "GDPR", "CCPA") that are linked to data assets through `governs` / `regulated by` relations.

**What migrates:** the policy and regulation names become `GOVERNANCE_POLICY` and `REGULATION` tags on the governed objects. The actual enforcement (masking, row access) is handled by row 11. Policy descriptions are preserved as comments.

**What doesn't migrate:** the policy document itself (the prose, the approval history, the version trail). In Collibra, a policy is a governed asset with its own lifecycle. In Snowflake, the policy is code (the masking or row access policy SQL), and the tag is a label.

**Why Partial:** the enforcement is stronger (row 11), but the documentary and audit trail for the policy asset itself stays external.

---

### Row 19: Privacy ROPA / processing activities

**What Collibra has:** Records of Processing Activities (ROPA) that document what personal data is processed, why, by whom, and under what legal basis. This is a GDPR Article 30 requirement.

**What migrates:** classification tags (PRIVACY_CATEGORY, SEMANTIC_CATEGORY) identify the personal data. Trust Center scanners can assess compliance posture. Contacts identify the data controller and processor.

**What doesn't migrate:** the structured ROPA document with its legal-basis fields, retention periods, cross-border transfer records, and data subject rights tracking. These are compliance-specific fields that Snowflake does not have as native objects.

**Why Partial:** the personal data inventory migrates (classification + tags). The ROPA document and its regulatory fields stay in an external compliance tool or document.

---

## Gap Capabilities

These capabilities do not migrate. They either need redesign or are natively available in Snowflake through a different mechanism.

| # | Collibra capability | Why it's a gap | Recommended approach |
|---|---|---|---|
| 20 | Ratings, comments, usage popularity | Snowflake has no social metadata layer (comments on assets, star ratings, usage-based popularity scores). | Usage popularity is natively available through `ACCESS_HISTORY` and `AGGREGATE_QUERY_HISTORY`, which track who queries what and how often. This is arguably better than manual ratings because it's based on actual usage, not self-reported interest. Comments and ratings have no equivalent. |
| 21 | Workflows (approval, certification, onboarding, access request) | Snowflake has no built-in workflow engine for multi-step approvals, routing, or escalation. | **Glossary:** use the native draft/approve/deprecate lifecycle in Business Glossary (Preview). **Listings:** use the built-in request approval on Marketplace listings. **Access requests:** build with Streamlit + a request table + a notification integration (Slack, email) + a task or procedure that grants access on approval. **Certification:** use tags (`CERTIFICATION_STATUS`) and a Streamlit review UI. Documented redesign patterns are in `docs/MIGRATION_GUIDE.md`. |

---

## Notes on Specific Rows

**Row 3 (ownership).** Snowflake ownership belongs to roles, not people. Each Collibra Owner is mapped to a functional role in `owners.roles`. The people themselves move to contacts (row 4). Direct responsibilities on an asset take precedence over ones inherited from the community or domain.

**Row 6 (glossary).** Business Terms whose only purpose is "synonym of X" are folded into X's synonym list (`fold_synonym_terms`). Approval is always by fully qualified name. The kit never calls `SYSTEM$APPROVE_ALL_GLOSSARY_*` without arguments, because that call approves the entire account-wide review queue.

**Row 11 (policies).** Collibra Protect also pushes policies down to Snowflake for enforcement. The difference after migration is that the policies are authored and owned in Snowflake. They are attached to tags, so new columns inherit them as soon as they are tagged, and every caller is covered: SQL clients, BI tools, Cortex, and AI agents. Policy generation is gated behind `--with-policies` because a policy takes effect on the next query.

**Row 12 (data quality).** The DQ dimension (Completeness, Uniqueness, Validity, Timeliness, Volume) is read from the Collibra "Finding Type" attribute. "Rule Type" is the Collibra DQ engine picklist (Custom Rule, Adaptive Rule, ...), not the dimension.

**Row 15 (lineage).**
- Snowflake-to-Snowflake edges are not pushed: `ACCESS_HISTORY` rebuilds them when the pipeline runs.
- BI tools covered by a Horizon connector are harvested by the connector and are not replayed.
- The External Lineage API accepts external-to-external edges. This was verified with HTTP 200 on the reference account.
- Limits and failure modes are listed in `docs/MIGRATION_GUIDE.md`, section 8.

**Connector breadth.** Collibra offers 80+ connectors. Horizon has fewer native metadata connectors:
- BI: QuickSight, Hex, Looker, Metabase, Power BI, Omni, Sigma, Tableau, ThoughtSpot
- Databases: Redshift, BigQuery, Databricks, Db2, MySQL, Oracle, PostgreSQL, SQL Server
- Transformation: dbt

For sources without a connector, push lineage with the OpenLineage REST API.
