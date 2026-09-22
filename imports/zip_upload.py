"""Bounded, read-only handling of untrusted Letterboxd export archives."""
import csv
from io import BytesIO, StringIO
import logging
import math
import stat
import struct
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib
from time import perf_counter

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile


REQUIRED_FILENAMES = ("ratings.csv", "watched.csv", "watchlist.csv")
MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_MEMBERS = 2000
MAX_CSV_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
MAX_DIRECTORY_BYTES = 2 * 1024 * 1024
MAX_MEMBER_NAME_LENGTH = 512
READ_CHUNK_BYTES = 64 * 1024
logger = logging.getLogger(__name__)


def _check_zip_envelope(upload):
    """Bound the central directory before ZipFile allocates its member objects."""
    upload.seek(0, 2)
    size = upload.tell()
    if size > MAX_ZIP_BYTES:
        raise ValidationError("The ZIP is too large. Upload an export of 25 MiB or less.")
    upload.seek(max(0, size - (65535 + 22)))
    tail = upload.read(65535 + 22)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) - end < 22:
        raise BadZipFile()
    _, disk, directory_disk, disk_count, count, directory_size, offset, comment = struct.unpack(
        "<4s4H2LH", tail[end:end + 22]
    )
    if disk or directory_disk or disk_count != count or len(tail) - end != 22 + comment:
        raise ValidationError("This ZIP format is not supported. Upload the original Letterboxd export.")
    if count > MAX_MEMBERS or directory_size > MAX_DIRECTORY_BYTES:
        raise ValidationError("The archive contains too many entries or too much ZIP metadata (maximum 2,000 entries).")
    if offset + directory_size != size - len(tail) + end:
        raise BadZipFile()
    upload.seek(0)


def _safe_member_name(member):
    name = member.orig_filename
    parts = name.rstrip("/").split("/")
    if (not name or len(name) > MAX_MEMBER_NAME_LENGTH or name.startswith("/")
            or "\\" in name or ":" in name
            or any(part in {"", ".", ".."} for part in parts)
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise ValidationError("The archive contains an unsafe filename. Upload the original Letterboxd ZIP.")
    kind = stat.S_IFMT(member.external_attr >> 16)
    if kind not in {0, stat.S_IFREG, stat.S_IFDIR}:
        raise ValidationError("The archive contains links or special files, which cannot be imported.")
    return parts[-1].casefold()


def _required_members(archive):
    members = archive.infolist()
    if len(members) > MAX_MEMBERS:
        raise ValidationError("The archive contains too many entries (maximum 2,000).")
    total = 0
    found = {}
    for member in members:
        basename = _safe_member_name(member)
        if member.flag_bits & 1:
            raise ValidationError("Password-protected or encrypted ZIP files cannot be imported.")
        if member.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
            raise ValidationError("This ZIP compression format is not supported. Upload the original Letterboxd export.")
        total += member.file_size
        if total > MAX_TOTAL_BYTES:
            raise ValidationError("The archive expands beyond the 64 MiB safety limit.")
        if member.file_size > max(1, member.compress_size) * MAX_COMPRESSION_RATIO:
            raise ValidationError("The archive has a suspicious compression ratio and cannot be imported.")
        if member.is_dir() or basename not in REQUIRED_FILENAMES:
            continue
        if basename in found:
            raise ValidationError(f"The archive contains multiple copies of {basename}.")
        if member.file_size > MAX_CSV_BYTES:
            raise ValidationError(f"{basename} exceeds the 16 MiB safety limit.")
        found[basename] = member
    missing = [ValidationError(f"The archive is missing {name}. Download a complete Letterboxd export.")
               for name in REQUIRED_FILENAMES if name not in found]
    if missing:
        raise ValidationError(missing)
    return found


def _read_member(archive, member):
    buffer = BytesIO()
    with archive.open(member) as source:
        while chunk := source.read(min(READ_CHUNK_BYTES, MAX_CSV_BYTES - buffer.tell() + 1)):
            if buffer.tell() + len(chunk) > MAX_CSV_BYTES:
                raise ValidationError("A required file expands beyond the 16 MiB safety limit.")
            buffer.write(chunk)
    if buffer.tell() != member.file_size:
        raise BadZipFile()
    return buffer.getvalue()


def _validate_csv(name, payload):
    """Validate structure before pandas/import matching; never echo private CSV values."""
    try:
        text = payload.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError()
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        headers = next(reader)
        required = {"Name", "Year", "Rating"} if name == "ratings.csv" else {"Name", "Year"}
        if not required.issubset(headers) or len(set(headers)) != len(headers):
            raise ValueError()
        positions = {key: headers.index(key) for key in required}
        for row in reader:
            if not row:  # pandas also ignores blank lines; header-only exports are valid.
                continue
            if len(row) != len(headers) or not row[positions["Name"]].strip():
                raise ValueError()
            year = row[positions["Year"]].strip()
            if year and (not year.isascii() or not year.isdigit() or not 1000 <= int(year) <= 9999):
                raise ValueError()
            if name == "ratings.csv":
                rating = float(row[positions["Rating"]])
                if not math.isfinite(rating) or not 0.5 <= rating <= 5 or rating * 2 != int(rating * 2):
                    raise ValueError()
    except (UnicodeError, csv.Error, StopIteration, ValueError, OverflowError):
        raise ValidationError(f"{name} is malformed. Download a fresh, unedited Letterboxd export.") from None


def read_letterboxd_zip(upload):
    """Return only three canonical UploadedFiles; no archive paths are written to disk."""
    started_at = perf_counter()
    if not upload.name.casefold().endswith(".zip"):
        raise ValidationError("Choose the ZIP file downloaded from Letterboxd. Do not extract it.")
    uploads = {}
    completed = False
    try:
        _check_zip_envelope(upload)
        with ZipFile(upload) as archive:
            members = _required_members(archive)
            for name in REQUIRED_FILENAMES:
                payload = _read_member(archive, members[name])
                _validate_csv(name, payload)
                uploads[name] = SimpleUploadedFile(name, payload, content_type="text/csv")
        completed = True
        return uploads
    except (BadZipFile, EOFError, OSError, RuntimeError, NotImplementedError, ValueError, struct.error, zlib.error):
        raise ValidationError("The ZIP is corrupt or unreadable. Download your Letterboxd export again.") from None
    finally:
        logger.info(
            "Letterboxd import performance stage=zip_open_csv_validation "
            "duration_ms=%.2f required_file_count=%s success=%s",
            (perf_counter() - started_at) * 1000,
            len(uploads),
            completed,
        )
        if not completed:
            for member_upload in uploads.values():
                member_upload.close()
        upload.seek(0)
