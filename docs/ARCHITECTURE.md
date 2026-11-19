# Architecture: Collibra to Horizon Migration

## Before and After

The migration moves governance metadata from Collibra into Snowflake Horizon Context. The data pipeline stays the same; what changes is where governance lives and how it's enforced.

### Pre-Migration: Governance in Collibra

```mermaid
flowchart LR
    subgraph collibra [Collibra]
        cTags[Tags + Classification]
        cDesc[Descriptions]
        cOwner[Ownership + Contacts]
        cGlossary[Revenue Glossary]
        cDQ[DQ Rulebook]
        cPolicies[Protect Policies]
        cLineage[Lineage Graph]
        cProducts[Data Products]
    end
    subgraph pipeline [Data Pipeline]
        s3[S3 Parquet]
        staging[STAGING_ORDERS]
        curated[CURATED_ORDERS]
        metrics[V_ORDER_METRICS]
        governed[V_ORDER_METRICS_GOVERNED]
        pbi[Power BI Report]
    end
    s3 --> staging --> curated --> metrics --> governed --> pbi
    collibra -.->|documents| pipeline
```

Collibra **documents** the pipeline but does not enforce policies at query time. A user querying `CURATED_ORDERS` directly bypasses Collibra's Protect rules.

### Post-Migration: Governance in Horizon

```mermaid
flowchart LR
    subgraph horizon [Snowflake Horizon]
        subgraph gov [Governance Layer]
            tags[Tags + Classification]
            desc[Descriptions]
            owner[Ownership + Contacts]
            glossary[Business Glossary]
            dmf[Data Metric Functions]
            masking[Tag-Based Masking]
            rap[Row Access Policy]
            sv[Semantic View]
            listing[Marketplace Listing]
        end
        subgraph pipeline [Data Pipeline]
            s3[S3 Parquet]
            staging[STAGING_ORDERS]
            curated[CURATED_ORDERS]
            metrics[V_ORDER_METRICS]
            governed[V_ORDER_METRICS_GOVERNED]
            pbi[Power BI Report]
        end
    end
    s3 --> staging --> curated --> metrics --> governed --> pbi
    masking -.->|enforces| curated
    rap -.->|enforces| curated
    dmf -.->|monitors| staging
    dmf -.->|monitors| curated
    glossary -.->|defines| sv
```

Horizon **enforces** policies inside the engine. Every query, every caller (including AI agents), sees governed data.

## Migration Kit Flow

```mermaid
flowchart TD
    subgraph export [Phase 1: Export]
        collibraAPI[Collibra REST API]
        inventory[inventory.json]
        assessment[assessment.md]
    end
    subgraph generate [Phase 2: Generate]
        mapping[mapping.yaml]
        sql01[APPLY_01 to APPLY_13]
    end
    subgraph apply [Phase 3: Apply]
        dryRun[Dry Run]
        liveApply[Apply with Gates]
        lineagePush[OpenLineage Push]
    end
    subgraph verify [Phase 4: Verify]
        reconcile[Reconcile 22/23]
    end
    collibraAPI --> inventory --> mapping --> sql01 --> dryRun --> liveApply --> lineagePush --> reconcile
```

## What Migrates (22/23 verified on EU account)

| # | Collibra | Horizon | Count | Status |
|---|---|---|---|---|
| 1 | Tags, attributes, domains | Object tags | 47 | PASS |
| 2 | Descriptions | Table/column comments | 35 | PASS |
| 3 | Owner responsibility | Role ownership | 4 | PASS |
| 4 | Stewardship | Contacts | 10 | PASS |
| 5 | Data Categories | PRIVACY_CATEGORY tag | 4 | PASS |
| 6 | Code Sets | Reference tables | 8 | PASS |
| 7 | KPIs + Dimensions | Semantic view | 8 | PASS |
| 8 | Glossary terms | Business Glossary | 18 | PASS |
| 9 | Term relations | Glossary relationships | 2 | PASS |
| 10 | Term associations | Glossary associations | 31 | PASS |
| 11 | DQ rules | DMFs with expectations | 6 | PASS |
| 12 | Protect masking | Tag-based masking | 4 | PASS |
| 12 | Protect row filter | Row access policy | 1 | PASS |
| 12 | Functional: analyst EMEA only | Row filter verified | 517 rows | PASS |
| 12 | Functional: masked PII | Masking verified | 0 leaks | PASS |
| 15 | Cross-platform lineage | OpenLineage (S3, PBI) | 12 edges | PASS |
| 15 | Internal lineage | Native ACCESS_HISTORY | 3 hops | PASS |
| 16 | Data Product | Org listing | 1 | FAIL (autofulfillment) |

## Key Difference

| | Collibra | Horizon |
|---|---|---|
| **Where policies live** | Beside the data | Inside the engine |
| **Enforcement** | Requires integration | Every query, every caller |
| **AI governance** | Not covered | Agent runs under caller's role |
| **Cost** | Separate license ($500K-$1M+) | Included in Snowflake |
| **Lineage** | 80+ connectors | Native + OpenLineage; PBI connector available |
| **Workflow** | Built-in approvals | Tags + tasks + Streamlit (gap) |
