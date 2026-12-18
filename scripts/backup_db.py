"""Automated PostgreSQL Backup Utility with Gzip Compression, SHA-256 Integrity Manifest & Retention Pruning.

Supports native `pg_dump` when available on PATH, and automatically falls back to a transactional
consistent JSON-lines snapshot via `psycopg2` so backups work everywhere (Windows, Linux, Docker).
"""
import argparse
import datetime
import gzip
import hashlib
import json
import os
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

from app.config import PRIMARY_DATABASE_URL
from app.database import get_connection
from app.logger import get_logger

_log = get_logger("backup")

BACKUP_TABLES_ORDER = [
    "schema_migrations",
    "data_sources",
    "emission_factors",
    "factor_change_logs",
    "users",
    "upload_batches",
    "standardized_activities",
    "calculated_emissions",
    "calculated_outcomes",
    "user_activity_logs",
]


def _json_default(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return str(obj)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def create_backup(output_dir: Path, retain_days: int = 30) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    pg_dump_bin = shutil.which("pg_dump")

    if pg_dump_bin and PRIMARY_DATABASE_URL:
        archive_path = output_dir / f"carbon_tracker_{stamp}.sql.gz"
        proc = subprocess.run(
            [pg_dump_bin, "--no-owner", "--no-privileges", PRIMARY_DATABASE_URL],
            capture_output=True,
            check=True,
            timeout=300,
        )
        with gzip.open(archive_path, "wb") as gz:
            gz.write(proc.stdout)
    else:
        archive_path = output_dir / f"carbon_tracker_{stamp}.jsonl.gz"
        conn = get_connection()
        try:
            with conn.cursor() as cur, gzip.open(archive_path, "wt", encoding="utf-8") as gz:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;")
                for tbl in BACKUP_TABLES_ORDER:
                    cur.execute(f"SELECT * FROM {tbl};")
                    cols = [d[0] for d in cur.description]
                    for row in cur.fetchall():
                        record = {"table": tbl, "row": dict(zip(cols, row))}
                        gz.write(json.dumps(record, default=_json_default) + "\n")
        finally:
            conn.close()

    digest = _sha256_file(archive_path)
    manifest_path = Path(f"{archive_path}.sha256")
    manifest_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    _log.info("Created verified database backup %s (sha256=%s)", archive_path, digest[:16])

    # Prune backups older than retain_days
    cutoff = datetime.datetime.now(datetime.timezone.utc).timestamp() - (retain_days * 86400)
    for old_file in output_dir.glob("carbon_tracker_*"):
        if old_file.stat().st_mtime < cutoff:
            try:
                os.remove(old_file)
            except OSError:
                pass

    return archive_path


def main():
    parser = argparse.ArgumentParser(description="Create a compressed, SHA-256 verified backup of carbon_tracker.")
    parser.add_argument("--output-dir", default="backups", help="Directory to store compressed backups")
    parser.add_argument("--retain-days", type=int, default=30, help="Days to retain historical backups")
    args = parser.parse_args()
    out = create_backup(Path(args.output_dir), retain_days=args.retain_days)
    print(f"Backup completed: {out}")


if __name__ == "__main__":
    main()
