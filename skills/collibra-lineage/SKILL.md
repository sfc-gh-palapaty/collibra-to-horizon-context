---
name: collibra-lineage
description: "Replays Collibra lineage into Snowflake Horizon as OpenLineage COMPLETE events over the external lineage REST API, including external-to-external edges and column-level lineage (S3 file fields to STAGING columns). Snowflake-to-Snowflake hops are skipped (native ACCESS_HISTORY) and Power BI hops are skipped (Horizon Power BI connector). Use when: migrating Collibra technical lineage, S3 or file lineage, column lineage, or verifying external lineage in Snowflake. Triggers: collibra lineage, openlineage, external lineage, column lineage, push_openlineage, INGEST LINEAGE, GET_LINEAGE, S3 lineage, Power BI lineage."
---

# collibra-lineage

## Purpose
Run `push_openlineage.py`: one OpenLineage COMPLETE event per Collibra lineage hop, with a `columnLineage`
facet when Collibra holds field-level relations. Posts to
`https://<account>.snowflakecomputing.com/api/v2/lineage/external-lineage` (`snowflake.account_identifier`,
`lineage.endpoint`). Snowflake datasets use namespace `snowflake.lineage_namespace`; S3 file assets become
datasets with namespace `s3://<bucket>` and the key as name.

Skipped by design:
- Snowflake -> Snowflake hops (`push_snowflake_to_snowflake: false`): native ACCESS_HISTORY lineage.
- BI tools with a Horizon connector (`skip_bi_tools_with_connector: [Power BI]`): harvested by the
  Horizon Power BI metadata connector (see `[ROOT]/demo/POWER_BI.md`). Replaying them would create duplicates.

## Prerequisites
- `INGEST LINEAGE` privilege granted ON ACCOUNT to the PAT's role.
- A Snowflake programmatic access token (PAT) whose default role can see every Snowflake object referenced
  in the events. If any object is invisible, the whole event is rejected (HTTP 400 / error 394919).
- PAT stored in macOS Keychain (prompted; never on the command line or in repo files):
  ```bash
  security add-generic-password -U -a <pat_keychain_account> -s snowflake-pat-collibra-mig -w
  ```
  Service and account must match `lineage.pat_keychain_service` / `lineage.pat_keychain_account`.
- Target Snowflake objects exist (`collibra-migrate` done).

## [ROOT] resolution
Walk up from this SKILL.md's directory (max 3 levels) until a directory containing
`config/mapping.yaml` AND `scripts/collibra_client.py` is found; that is [ROOT].
If [ROOT] is under `~/.snowflake/cortex/plugins/` or `remote-cache/`, copy `config/mapping.example.yaml`
to the user's working directory and write `exports/` and `generated/` there, never inside the plugin
directory (edits there are lost on update).

[WORK] holds `config/`, `exports/`, `generated/`. Use `[ROOT]/.venv/bin/python` if present, else `python3`.

```bash
PY="[ROOT]/.venv/bin/python"; [ -x "$PY" ] || PY=python3
cd "[WORK]"
```

## API facts
- Only `eventType: COMPLETE` events are accepted.
- External -> external edges ARE supported (e.g. S3 file -> S3 file).
- `columnLineage` facet is best-effort; `inputFields` must reference datasets present in the same event's `inputs`.
- Limits: 20,000 external edges per account (`account_edge_limit`), 15,000 edges per event (`max_edges_per_event`).
- Edges INTO a Snowflake object break if the object is recreated (CREATE OR REPLACE). Re-push after rebuilds.
- The `:get` retrieve endpoint requires a Snowflake-node anchor (verified error 394916); verify with
  `SNOWFLAKE.CORE.GET_LINEAGE` from a Snowflake object instead.
- Native ACCESS_HISTORY lineage for Snowflake -> Snowflake hops can take about 3 hours to appear.

## Steps
1. Dry-run: build events and print them without posting.
   ```bash
   "$PY" "[ROOT]/scripts/push_openlineage.py" --mapping config/mapping.yaml --dry-run
   ```
   Review hop count, skipped hops (Snowflake->Snowflake, Power BI) and edge totals against the limits.
2. Push after confirmation:
   ```bash
   "$PY" "[ROOT]/scripts/push_openlineage.py" --mapping config/mapping.yaml
   ```
   Read `exports/lineage_push_results.json`: HTTP status per event.
3. Verify from a Snowflake anchor:
   ```sql
   SELECT SOURCE_OBJECT_NAME, SOURCE_OBJECT_DOMAIN, TARGET_OBJECT_NAME, DISTANCE
   FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
     '<database>.<schema>.STAGING_ORDERS', 'TABLE', 'UPSTREAM', 3));
   SELECT * FROM TABLE(SNOWFLAKE.CORE.GET_LINEAGE(
     '<database>.<schema>.STAGING_ORDERS.CUSTOMER_EMAIL', 'COLUMN', 'UPSTREAM', 2));
   ```
   Expect S3 dataset nodes upstream of STAGING. Downstream Snowflake hops appear after ACCESS_HISTORY lands.
4. BI hop: set up the Horizon Power BI connector per `[ROOT]/demo/POWER_BI.md` and verify DOWNSTREAM from the
   governed view.
5. To remove pushed edges (rollback or re-push cleanly):
   ```bash
   "$PY" "[ROOT]/scripts/push_openlineage.py" --mapping config/mapping.yaml --delete
   ```

## Stop points
- Before step 2: confirm the event set from the dry-run. Pushed edges count against the account limit.
- Before step 5: `--delete` removes the kit's external edges; confirm explicitly.

## Outputs
- Snowflake external lineage nodes and edges (table and column level).
- `[WORK]/exports/lineage_push_results.json`

## Troubleshooting
- 400 / 394919: PAT default role cannot see a referenced Snowflake object; grant access or change the default role.
- 401 / 403: PAT expired, wrong Keychain item, or missing `INGEST LINEAGE`.
- 394916 on `:get`: expected without a Snowflake anchor; use `GET_LINEAGE`.
- Edges vanished after a rebuild: object was recreated; re-run step 2.
- Column edges missing while table edges exist: `inputFields` referenced a dataset not in `inputs`, or
  the facet was dropped best-effort; check the dry-run event.
- Duplicate BI nodes: a BI hop was replayed while the Horizon connector also harvests it; keep the tool in
  `skip_bi_tools_with_connector` and `--delete` then re-push.
- Edge limit errors: split scope or prune unneeded hops.

## Related skills
- Step 7 of 8 in `collibra-start`, which owns the order. When this skill finishes, or if it was triggered directly
  mid-migration, load `collibra-to-horizon:collibra-start` for progress and sign-off before any other step.
- `collibra-migrate` (objects must exist), `migration-reconcile`.
