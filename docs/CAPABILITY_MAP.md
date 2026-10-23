# Capability Map: Collibra -> Snowflake Horizon Context

This map lists each Collibra governance capability, the Snowflake Horizon feature it migrates to, the part of the kit that performs the migration, and how complete the migration is. Row numbers match the `Row` column in `exports/assessment.md`, which `scripts/collibra_export.py` generates.

`APPLY_NN` refers to `generated/APPLY_NN_*.sql`. `scripts/generate_sql.py` produces these files from `exports/inventory.json` and `config/mapping.yaml`, and `scripts/apply_migration.py` applies them.

**Fit ratings**

- **Full**: the capability migrates and behaves equivalently in Snowflake.
- **Partial**: the core intent migrates. Some structure or behavior changes, or stays outside Snowflake.
- **Gap**: the capability does not migrate. Either Snowflake already provides it natively or it has to be redesigned.

Some targets are preview features: Business Glossary / Business Ontology and Horizon Context. Confirm enablement with your Snowflake account team. No GA dates are committed.

| # | Collibra capability | Horizon / Snowflake target | Migration mechanism (kit file) | Fit |
|---|---|---|---|---|
| 1 | Tags, custom attributes | Object tags with `ALLOWED_VALUES` on tables, views and columns | `APPLY_02` (tags); `tags.key_map`, `tags.flag_map`, `attribute_tags` | Full |
| 2 | Description / Definition attributes | `COMMENT ON` table, view, column | `APPLY_03` (comments); `descriptions` | Full |
| 3 | Owner responsibility | Role ownership via `GRANT OWNERSHIP ... COPY CURRENT GRANTS` | `APPLY_04` (ownership); `owners.roles` | Full |
| 4 | Steward / Custodian / SME / approver responsibilities | Snowflake `CONTACT` objects with `STEWARD`, `SUPPORT`, `ACCESS_APPROVAL` purposes | `APPLY_05` (contacts); `contacts` | Full |
| 5 | Communities / Domains hierarchy | `COLLIBRA_DOMAIN` tag, glossary domain, database/schema layout | `APPLY_02` (domain tag), `APPLY_09` (glossary domain); `domains` | Partial: no folder tree |
| 6 | Business Terms, synonyms, term relations, term-to-column links | Business Glossary (Private Preview) terms, synonyms, relationships, representations | `APPLY_09` (terms), `APPLY_12` (relationships, representations); `glossary` | Full (preview) |
| 7 | Asset status / certification | Glossary Draft / Approved / Deprecated; `CERTIFICATION_STATUS` and `COLLIBRA_STATUS` tags | `APPLY_02`, `APPLY_09`; `glossary.status_actions`, `tags.status_tag` | Full |
| 8 | KPIs / Business Dimensions | Semantic view metrics and dimensions; glossary `METRIC` entries bound to the semantic view | `APPLY_08` (semantic view), `APPLY_09`; `glossary.semantic_view` | Full |
| 9 | Reference data code sets / values | `REF_` tables plus tags with `ALLOWED_VALUES` | `APPLY_07` (reference data); `reference_data` | Partial: crosswalks become lookup tables |
| 10 | Data classification / Data Categories | `SNOWFLAKE.CORE.PRIVACY_CATEGORY` / `SEMANTIC_CATEGORY` tags, `DATA_CATEGORY` tag; custom classifiers for Collibra-specific classes | `APPLY_06` (classification); `classification` | Full |
| 11 | Collibra Protect masking / row filters | Tag-based masking policy, row access policy, projection policy | `APPLY_11` (policies, gated by `--with-policies`); `policies` | Full: enforced at query time for every caller, including AI agents |
| 12 | Collibra DQ rules / metrics / thresholds | Data Metric Functions with `EXPECTATION` clauses and schedules | `APPLY_10` (DMFs); `data_quality` | Partial: adaptive (ML) rules have to be re-created as explicit rules |
| 13 | Data Contracts | DMF expectations, freshness, contacts, `DATA_CONTRACT` tag | `APPLY_10`, `APPLY_05`, `APPLY_02`; `data_quality.contract_tag` | Partial |
| 14 | Data Marketplace / Data Products / access requests | Internal Marketplace organization listing with request approval | `APPLY_13` (listing, gated by `--with-listing`); `data_products` | Partial |
| 15 | Technical and business lineage, including column level | Native `ACCESS_HISTORY` (Snowflake to Snowflake); OpenLineage REST external lineage (external to external and external to Snowflake, column-level facet); Horizon BI / database connectors | `scripts/push_openlineage.py`; `lineage` | Full |
| 16 | Diagrams / traceability | Snowsight Catalog lineage graph; `SNOWFLAKE.CORE.GET_LINEAGE` | Native; no migration needed once row 15 is done | Full |
| 17 | AI Governance use cases / models | `AI_USE_CASE` tag; Model Registry tags/comments; lineage to training data | `APPLY_02`; `ai.use_case_tag` | Partial |
| 18 | Policies / Standards / Regulations assets | `REGULATION` and `GOVERNANCE_POLICY` tags; policy comments | `APPLY_02`, `APPLY_11`; `policies.regulation_tag`, `policies.policy_tag` | Partial: policy documents stay external |
| 19 | Privacy ROPA / processing activities | Tags, classification, Trust Center | `APPLY_02`, `APPLY_06` | Partial |
| 20 | Ratings, comments, usage popularity | Not migrated. Popularity comes natively from `ACCESS_HISTORY` | None | Gap |
| 21 | Workflows (approval, certification, onboarding, access request) | Redesign: glossary draft/approve, listing approvals, Tasks + Streamlit | None. Documented redesign patterns in `docs/MIGRATION_GUIDE.md` | Gap |

## Notes on specific rows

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
