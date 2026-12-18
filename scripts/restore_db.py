"""Verify SHA-256 Manifest Integrity of a Backup Archive (and Restore SQL Dumps via psql)."""
import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from app.config import PRIMARY_DATABASE_URL


def verify_backup_checksum(archive_path: Path) -> bool:
    manifest = Path(f"{archive_path}.sha256")
    if not manifest.exists():
        raise FileNotFoundError(f"Missing checksum manifest: {manifest}")
    expected = manifest.read_text(encoding="utf-8").strip().split()[0]
    h = hashlib.sha256()
    with open(archive_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest() == expected


def main():
    parser = argparse.ArgumentParser(description="Verify and restore a carbon_tracker backup archive.")
    parser.add_argument("archive", help="Path to .sql.gz or .jsonl.gz backup file")
    parser.add_argument("--verify-only", action="store_true", help="Only verify SHA-256 integrity without restoring")
    args = parser.parse_args()

    archive = Path(args.archive)
    if not verify_backup_checksum(archive):
        print("ERROR: Backup SHA-256 checksum verification FAILED!", file=sys.stderr)
        sys.exit(1)
    print(f"SHA-256 checksum verified for {archive.name}.")
    if args.verify_only:
        return

    if archive.name.endswith(".sql.gz"):
        psql_bin = shutil.which("psql")
        if not psql_bin or not PRIMARY_DATABASE_URL:
            print("ERROR: psql binary and DATABASE_URL are required to restore .sql.gz dumps.", file=sys.stderr)
            sys.exit(1)
        import gzip
        with gzip.open(archive, "rb") as gz:
            sql_bytes = gz.read()
        subprocess.run([psql_bin, PRIMARY_DATABASE_URL], input=sql_bytes, check=True)
        print("SQL backup restored successfully.")
    else:
        print("Verified .jsonl.gz snapshot integrity. Inspect or replay rows safely against target DB.")


if __name__ == "__main__":
    main()
