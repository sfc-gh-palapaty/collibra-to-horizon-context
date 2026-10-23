"""Land the demo source file in S3 (the true origin of the lineage chain).

Generates a deterministic synthetic orders parquet and uploads it with the AWS CLI.
Credentials come from an AWS CLI profile; nothing is read from or written to this repo.

Run:
    python3 scripts/upload_raw_to_s3.py --profile collibra-demo
    python3 scripts/upload_raw_to_s3.py --profile collibra-demo --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import random
import subprocess
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

DEFAULT_URI = "s3://iceberg-curated-blog-data-alapaty/collibra_migration/raw/orders/orders.parquet"

# Column contract shared with Collibra (S3 Fields) and STAGING_ORDERS. Keep in sync with config/mapping.yaml.
SCHEMA = pa.schema([
    ("order_id", pa.int64()),
    ("customer_id", pa.string()),
    ("customer_email", pa.string()),
    ("customer_phone", pa.string()),
    ("order_date", pa.date32()),
    ("region", pa.string()),
    ("gross_amount", pa.float64()),
    ("discount_amount", pa.float64()),
    ("channel", pa.string()),
])


def build_table(rows: int, seed: int) -> pa.Table:
    rnd = random.Random(seed)
    base = dt.date(2026, 10, 1)
    regions, channels = ["NA", "EMEA", "APAC", "LATAM"], ["WEB", "STORE", "PARTNER"]
    cols: dict[str, list] = {f.name: [] for f in SCHEMA}
    for i in range(rows):
        c = i % 250
        cols["order_id"].append(1000 + i)
        cols["customer_id"].append(f"C{c:04d}")
        cols["customer_email"].append(f"customer{c}@example.com")
        cols["customer_phone"].append(f"+1-555-{(i * 37) % 10000:04d}")
        cols["order_date"].append(base - dt.timedelta(days=i % 365))
        cols["region"].append(regions[i % 4])
        cols["gross_amount"].append(round(rnd.uniform(10, 2500), 2))
        cols["discount_amount"].append(round(rnd.uniform(0, 50), 2))
        cols["channel"].append(channels[i % 3])
    return pa.table(cols, schema=SCHEMA)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True, help="AWS CLI profile with write access to the bucket")
    ap.add_argument("--uri", default=DEFAULT_URI)
    ap.add_argument("--rows", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    table = build_table(args.rows, args.seed)
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "orders.parquet"
        pq.write_table(table, path)
        print(f"generated {table.num_rows} rows, {path.stat().st_size} bytes -> {args.uri}")
        if args.dry_run:
            return
        subprocess.run(["aws", "s3", "cp", str(path), args.uri, "--profile", args.profile], check=True)
        subprocess.run(["aws", "s3", "ls", args.uri, "--profile", args.profile], check=True)


if __name__ == "__main__":
    main()
