"""Zip-Bomb & Malicious Office Archive Guard for .xlsx and .docx Uploads."""
import io
import zipfile
from pathlib import Path
from app.config import (
    MAX_UNCOMPRESSED_ZIP_BYTES,
    MAX_UNCOMPRESSED_ZIP_MB,
    MAX_ZIP_COMPRESSION_RATIO,
    MAX_ZIP_ENTRIES,
)


class ArchiveSafetyError(ValueError):
    """Raised when an uploaded Office zip archive (.xlsx/.docx) violates zip-bomb or XML safety limits."""


NESTED_ARCHIVE_SUFFIXES = (".zip", ".gz", ".bz2", ".xz", ".7z", ".tar", ".rar")


def validate_office_archive_safety(source: str | Path | bytes, filename_hint: str = "") -> None:
    """Inspect .xlsx / .docx zip headers BEFORE extraction to block zip bombs and XML entity bombs."""
    ext = Path(filename_hint or (str(source) if not isinstance(source, (bytes, bytearray)) else "")).suffix.lower()
    if ext not in {".xlsx", ".docx"}:
        return

    target = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    try:
        with zipfile.ZipFile(target, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise ArchiveSafetyError(
                    f"Archive rejected: contains {len(infos)} internal entries (limit is {MAX_ZIP_ENTRIES})."
                )

            total_uncompressed = 0
            total_compressed = 0
            for info in infos:
                name_lower = info.filename.lower()
                if ".." in Path(name_lower).parts:
                    raise ArchiveSafetyError("Archive rejected: unsafe relative path traversal detected.")
                if name_lower.endswith(NESTED_ARCHIVE_SUFFIXES):
                    raise ArchiveSafetyError("Archive rejected: nested compressed archives are not permitted.")

                file_size = max(0, int(info.file_size))
                comp_size = max(1, int(info.compress_size))
                total_uncompressed += file_size
                total_compressed += comp_size

                if total_uncompressed > MAX_UNCOMPRESSED_ZIP_BYTES:
                    raise ArchiveSafetyError(
                        f"Archive rejected: uncompressed size exceeds the {MAX_UNCOMPRESSED_ZIP_MB} MB safety limit."
                    )

                # Flag extreme compression ratios once uncompressed payload exceeds 1 MB
                if file_size > 1024 * 1024 and (file_size / comp_size) > MAX_ZIP_COMPRESSION_RATIO:
                    raise ArchiveSafetyError(
                        "Archive rejected: suspicious compression ratio detected (potential zip bomb)."
                    )

                # Check XML members for DTD / Billion-Laughs entity expansion declarations
                if name_lower.endswith((".xml", ".rels")) and file_size > 0:
                    with zf.open(info, "r") as xml_stream:
                        head_chunk = xml_stream.read(8192)
                        if b"<!ENTITY" in head_chunk.upper() or b"<!DOCTYPE" in head_chunk.upper():
                            raise ArchiveSafetyError(
                                "Archive rejected: XML DTD/ENTITY declarations are not permitted."
                            )

            if total_uncompressed > 1024 * 1024 and (total_uncompressed / max(1, total_compressed)) > MAX_ZIP_COMPRESSION_RATIO:
                raise ArchiveSafetyError(
                    "Archive rejected: overall archive compression ratio exceeds safety threshold."
                )
    except ArchiveSafetyError:
        raise
    except zipfile.BadZipFile as exc:
        raise zipfile.BadZipFile("File is not a valid Office Open XML (.xlsx/.docx) archive.") from exc
