# Architecture: Collibra to Horizon Migration

## Before and After

The migration moves governance metadata from Collibra into Snowflake Horizon catalog. The data pipeline stays the same; what changes is where governance lives and how it's enforced.

### Pre-Migration: Governance in Collibra

```mermaid
flowchart TB
    subgraph collibra [Collibra - Documents the Pipeline]
        direction LR
        cTags[Tags]
        cDesc[Descriptions]
        cOwner[Ownership]
        cGlossary[Glossary]
        cDQ[DQ Rules]
        cPolicies[Protect]
        cLineage[Lineage]
        cProducts[Products]
    end

    subgraph pipeline [Data Pipeline - Unchanged]
        direction LR
        s3[S3 Parquet] --> staging[STAGING_ORDERS] --> curated[CURATED_ORDERS] --> metrics[V_ORDER_METRICS] --> governed[V_ORDER_METRICS_GOVERNED] --> pbi[Power BI]
    end

    collibra -.->|"documents but does not enforce"| pipeline
```

Collibra **documents** the pipeline but does not enforce policies at query time. A user querying `CURATED_ORDERS` directly bypasses Collibra's Protect rules.

### Post-Migration: Governance in Horizon

```mermaid
flowchart TB
    subgraph horizon [Snowflake Horizon - Enforces at Query Time]
        subgraph gov [Governance Layer]
            direction LR
            tags[Tags]
            masking[Masking]
            rap[Row Policy]
            dmf[DMFs]
            glossary[Glossary]
            sv[Semantic View]
            desc[Descriptions]
            owner[Ownership]
            listing[Listing]
        end

        subgraph pipeline [Data Pipeline - Same Objects]
            direction LR
            s3[S3 Parquet] --> staging[STAGING_ORDERS] --> curated[CURATED_ORDERS] --> metrics[V_ORDER_METRICS] --> governed[V_ORDER_METRICS_GOVERNED] --> pbi[Power BI]
        end

        gov -.->|"enforces on every query"| pipeline
    end
```

Horizon **enforces** policies inside the engine. Every query, every caller (including AI agents), sees governed data.

### Side by Side

```mermaid
flowchart LR
    subgraph before [BEFORE: Collibra]
        direction TB
        bGov[8 Governance Objects]
        bPipe[S3 -> SF -> PBI]
        bGov -.->|documents| bPipe
    end

    migrationKit[Migration Kit\n13 SQL Steps\nOpenLineage\n22/23 Reconcile]

    subgraph after [AFTER: Horizon]
        direction TB
        aGov[9 Governance Objects]
        aPipe[S3 -> SF -> PBI]
        aGov -.->|enforces| aPipe
    end

    before --> migrationKit --> after
```

## Migration Kit Flow

```mermaid
flowchart LR
    subgraph p1 [Phase 1: Export]
        direction TB
        collibraAPI[Collibra API]
        collibraAPI --> inventory[inventory.json]
        collibraAPI --> assessment[assessment.md]
    end

    subgraph p2 [Phase 2: Generate]
        direction TB
        mapping[mapping.yaml]
        mapping --> sqlFiles[APPLY_01 to 13]
    end

    subgraph p3 [Phase 3: Apply]
        direction TB
        dryRun[Dry Run]
        dryRun --> liveApply[Apply with Gates]
        liveApply --> lineage[OpenLineage Push]
    end

    subgraph p4 [Phase 4: Verify]
        reconcile[Reconcile 22/23]
    end

    p1 --> p2 --> p3 --> p4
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
| **Lineage** | 80+ connectors | 18 Native Connectors in PuPr + OpenLineage API avbl to post lineage to Snowflake; |
| **Workflow** | Built-in approvals | Tags + tasks + Streamlit (gap) |
