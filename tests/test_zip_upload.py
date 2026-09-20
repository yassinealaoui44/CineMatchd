from io import BytesIO
import logging
from pathlib import Path
import stat
import struct
import sys
from unittest.mock import patch
from zipfile import ZIP_BZIP2, ZIP_STORED, ZipFile, ZipInfo

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils.datastructures import MultiValueDict

from config.logging import SafeFormatter
from imports.forms import LetterboxdImportForm
from imports.models import ImportJob
from imports.services import ImportProcessingError, run_letterboxd_import
from imports.tests import CSV_FILES, export_zip, import_result
from imports import zip_upload
from library.models import UserMovie
from movies.models import Movie


def read_and_close(upload):
    files = zip_upload.read_letterboxd_zip(upload)
    try:
        return {name: file.read() for name, file in files.items()}
    finally:
        for file in files.values():
            file.close()


@pytest.mark.parametrize("prefix", ["", "letterboxd-export/", "export/subfolder/"])
def test_original_nested_and_extra_files(prefix):
    members = [(prefix + name.upper(), value) for name, value in CSV_FILES.items()]
    members += [(prefix + "reviews.csv", b"Not valid CSV; must never be parsed"), ("lists/", b"")]
    with patch.object(ZipFile, "extractall", side_effect=AssertionError("No extraction")), \
         patch.object(ZipFile, "extract", side_effect=AssertionError("No extraction")):
        assert read_and_close(export_zip(members)) == CSV_FILES


@pytest.mark.parametrize("missing", zip_upload.REQUIRED_FILENAMES)
def test_missing_required_file(missing):
    with pytest.raises(ValidationError, match=f"missing {missing}"):
        read_and_close(export_zip([(name, value) for name, value in CSV_FILES.items() if name != missing]))


def test_duplicate_basename_in_separate_directory_is_rejected():
    with pytest.raises(ValidationError, match="multiple copies of ratings.csv"):
        read_and_close(export_zip([*CSV_FILES.items(), ("other/RATINGS.CSV", CSV_FILES["ratings.csv"])]))


def test_multiple_uploaded_archives_are_not_silently_accepted():
    form = LetterboxdImportForm(data={}, files=MultiValueDict({"letterboxd_zip": [export_zip(), export_zip()]}))
    assert not form.is_valid()
    assert "Choose one Letterboxd export ZIP." in form.errors["letterboxd_zip"]


@pytest.mark.parametrize("name,payload,error", [
    ("export.csv", b"Name,Year", "Choose the ZIP"),
    ("export.zip", b"Name,Year", "corrupt"),
    ("export.zip", b"PK\x03\x04truncated", "corrupt"),
])
def test_wrong_or_corrupt_upload(name, payload, error):
    with pytest.raises(ValidationError, match=error):
        read_and_close(SimpleUploadedFile(name, payload))


@pytest.mark.parametrize("name", ["../ratings.csv", "/ratings.csv", "C:/ratings.csv",
    "a/../ratings.csv", "a//ratings.csv", "a/./ratings.csv", "folder/\x01odd.csv", "a" * 513])
def test_unsafe_archive_members_are_rejected_even_if_unrelated(name):
    with pytest.raises(ValidationError, match="unsafe filename"):
        read_and_close(export_zip([*CSV_FILES.items(), (name, b"ignored")]))


def test_raw_backslash_member_is_rejected_on_every_platform():
    # ZipInfo normalizes backslashes when *writing* on Windows; mutate the wire bytes.
    upload = export_zip([*CSV_FILES.items(), ("folder/ratings.csv", b"ignored")])
    payload = upload.read().replace(b"folder/ratings.csv", b"folder\\ratings.csv")
    with pytest.raises(ValidationError, match="unsafe filename"):
        read_and_close(SimpleUploadedFile("export.zip", payload))


def test_symlink_is_rejected():
    link = ZipInfo("link.csv")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValidationError, match="links or special"):
        read_and_close(export_zip([*CSV_FILES.items(), (link, b"/outside")]))


def test_encrypted_flag_is_rejected_before_decompression():
    payload = bytearray(export_zip().read())
    central = payload.index(b"PK\x01\x02")
    flags = struct.unpack_from("<H", payload, central + 8)[0]
    struct.pack_into("<H", payload, central + 8, flags | 1)
    with pytest.raises(ValidationError, match="encrypted"):
        read_and_close(SimpleUploadedFile("encrypted.zip", bytes(payload)))


def test_crc_corruption_is_reported():
    payload = bytearray(export_zip(compression=ZIP_STORED).read())
    location = payload.index(b"Arrival")
    payload[location] = ord("X")
    with pytest.raises(ValidationError, match="corrupt"):
        read_and_close(SimpleUploadedFile("bad.zip", bytes(payload)))


@pytest.mark.parametrize("limit,value,message", [
    ("MAX_ZIP_BYTES", 100, "ZIP is too large"),
    ("MAX_CSV_BYTES", 20, "16 MiB"),
    ("MAX_TOTAL_BYTES", 50, "64 MiB"),
    ("MAX_MEMBERS", 2, "too many entries"),
    ("MAX_DIRECTORY_BYTES", 20, "too much ZIP metadata"),
])
def test_configured_safety_limits(monkeypatch, limit, value, message):
    monkeypatch.setattr(zip_upload, limit, value)
    with pytest.raises(ValidationError, match=message):
        read_and_close(export_zip())


def test_actual_upload_length_is_checked_not_reported_size(monkeypatch):
    upload = export_zip()
    upload.size = 1
    monkeypatch.setattr(zip_upload, "MAX_ZIP_BYTES", 100)
    with pytest.raises(ValidationError, match="ZIP is too large"):
        read_and_close(upload)


def test_compression_bomb_rejected_without_reading_payload():
    upload = export_zip([*CSV_FILES.items(), ("reviews.csv", b"A" * 1000000)])
    with patch.object(ZipFile, "open", side_effect=AssertionError("Must reject before opening")):
        with pytest.raises(ValidationError, match="compression ratio"):
            read_and_close(upload)


def test_stream_limit_does_not_trust_declared_member_size(monkeypatch):
    monkeypatch.setattr(zip_upload, "MAX_CSV_BYTES", 10)
    member = ZipInfo("ratings.csv")
    member.file_size = 1
    class Archive:
        def open(self, member):
            return BytesIO(b"x" * 20)
    with pytest.raises(ValidationError, match="expands beyond"):
        zip_upload._read_member(Archive(), member)


@pytest.mark.parametrize("payload", [b"", b"not,csv\n", b"Name,Year,Rating\nPrivate,year,5\n",
    b"Name,Year,Rating\nPrivate,2020,6\n", b"Name,Year,Rating\nPrivate,2020,nan\n",
    b'Name,Year,Rating\n"unclosed,2020,5', b"Name,Year,Rating\nPrivate,2020,5,extra\n",
    b"Name,Year,Rating\n\xff,2020,5\n", b"Name,Year,Rating\nPrivate\x00,2020,5\n"])
def test_malformed_csv_has_friendly_error_without_contents(payload):
    members = dict(CSV_FILES, **{"ratings.csv": payload})
    with pytest.raises(ValidationError, match="ratings.csv is malformed") as error:
        read_and_close(export_zip(members.items()))
    assert "Private" not in str(error.value)


def test_utf8_bom_crlf_quoted_titles_and_header_only_files_are_supported():
    payload = b'\xef\xbb\xbfDate,Name,Year,Letterboxd URI,Rating\r\n2026-01-01,"Example, The",2020,https://example.test,4.5\r\n'
    members = dict(CSV_FILES, **{"ratings.csv": payload})
    assert read_and_close(export_zip(members.items()))["ratings.csv"] == payload


def test_unusual_compression_is_rejected():
    with pytest.raises(ValidationError, match="compression format"):
        read_and_close(export_zip(compression=ZIP_BZIP2))


@pytest.mark.django_db
def test_failed_import_keeps_user_state_and_cleans_temporary_files(client):
    user = get_user_model().objects.create_user(username="zip-failure")
    movie = Movie.objects.create(catalog_index=8, title="Arrival", year=2016)
    original = UserMovie.objects.create(user=user, movie=movie, rating=4, watched=True)
    client.force_login(user)
    form = LetterboxdImportForm(data={}, files={"letterboxd_zip": export_zip()})
    assert form.is_valid()
    directories = []
    def fail(directory):
        directories.append(Path(directory))
        assert sorted(p.name for p in Path(directory).iterdir()) == sorted(CSV_FILES)
        raise ValueError("private-history must not appear")
    with patch("imports.services._process_transient_import", side_effect=fail):
        with pytest.raises(ImportProcessingError):
            run_letterboxd_import(user, form.uploads_by_filename())
    form.close_uploads()
    assert all(not path.exists() for path in directories)
    original.refresh_from_db()
    assert original.rating == 4 and UserMovie.objects.count() == 1
    assert ImportJob.objects.get().status == ImportJob.Status.FAILED
    user.profile.refresh_from_db()
    assert user.profile.onboarding_completed_at is None


@pytest.mark.django_db
def test_partial_user_persistence_rolls_back_and_view_closes_adapted_files(client):
    user = get_user_model().objects.create_user(username="zip-rollback")
    movie = Movie.objects.create(catalog_index=8, title="Arrival", year=2016)
    interaction = UserMovie.objects.create(user=user, movie=movie, rating=4)
    client.force_login(user)
    from imports import services
    persist = services._persist_user_history
    def fail_after_persist(*args):
        persist(*args)
        raise RuntimeError("do not expose")
    with patch("imports.services._process_transient_import", return_value=import_result()), \
         patch("imports.services._persist_user_history", side_effect=fail_after_persist):
        response = client.post(reverse("imports:index"), {"letterboxd_zip": export_zip()})
    assert response.status_code == 200
    assert b"couldn&#x27;t process" in response.content
    assert b"do not expose" not in response.content
    interaction.refresh_from_db()
    assert interaction.rating == 4 and UserMovie.objects.count() == 1
    assert ImportJob.objects.get().status == ImportJob.Status.FAILED
    assert all(file.closed for file in response.context["form"].uploads_by_filename().values())


def test_safe_exception_trace_contains_call_sites_but_no_private_values():
    try:
        try:
            raise ValueError("TMDB-token and CSV contents")
        except ValueError as cause:
            raise RuntimeError("DATABASE_URL=password") from cause
    except RuntimeError:
        record = logging.LogRecord("imports.services", logging.ERROR, __file__, 1,
            "Letterboxd import failed user_id=1 job_id=2 stage=process_catalog_import", (), sys.exc_info())
    output = SafeFormatter().format(record)
    assert "user_id=1 job_id=2 stage=process_catalog_import" in output
    assert "test_zip_upload.py:" in output
    assert "Exception type: ValueError" in output and "Exception type: RuntimeError" in output
    assert all(secret not in output for secret in ("TMDB-token", "CSV contents", "DATABASE_URL", "password"))
