# collibra-to-horizon

Migrates governance metadata from a Collibra community into Snowflake Horizon Context.
The kit exports Collibra to a catalog-neutral inventory, maps it through `config/mapping.yaml`,
generates reviewable SQL (`generated/APPLY_01..13_*.sql`), applies it (dry-run by default),
pushes external lineage over OpenLineage, and reconciles the result.

## Skills

| Skill | Covers |
|---|---|
| `collibra-assess` | Credentials, Collibra export, assessment review, mapping decisions |
| `collibra-migrate` | Generate SQL; governance schema, tags, comments, ownership, contacts (01-05) |
| `collibra-glossary` | Reference data, semantic view, Business Glossary draft and approve (07, 08, 09, 12) |
| `collibra-protect` | Classification and Collibra Protect -> masking / row access policies (06, 11) |
| `collibra-quality` | Collibra DQ -> Data Metric Functions with expectations, data contracts (10) |
| `collibra-products` | Data products -> internal Marketplace listing, AI use cases (13) |
| `collibra-lineage` | External and column-level lineage via OpenLineage REST |
| `migration-reconcile` | PASS/FAIL report per capability and remediation loop |

## Start

Run `$collibra-assess`. It confirms credentials, exports the community, and walks through
`mapping.yaml` before any SQL is generated. Nothing is executed against Snowflake until you
explicitly approve an `--apply` step.

Order: `collibra-assess` -> `collibra-migrate` -> `collibra-glossary` -> `collibra-protect`
-> `collibra-quality` -> `collibra-products` -> `collibra-lineage` -> `migration-reconcile`.
