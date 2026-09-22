from io import BytesIO
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile
from unittest.mock import patch

import pandas as pd

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from library.models import UserMovie
from movies.models import Movie

from .forms import LetterboxdImportForm
from .zip_upload import REQUIRED_FILENAMES
from .models import ImportJob


User = get_user_model()


CSV_FILES = {
    "ratings.csv": b"Date,Name,Year,Letterboxd URI,Rating\n2026-01-01,Arrival,2016,https://letterboxd.com/film/arrival/,5\n",
    "watched.csv": b"Date,Name,Year,Letterboxd URI\n2026-01-01,Arrival,2016,https://letterboxd.com/film/arrival/\n",
    "watchlist.csv": b"Date,Name,Year,Letterboxd URI\n",
}


def export_zip(members=None, *, name="letterboxd-export.zip", compression=ZIP_DEFLATED):
    buffer = BytesIO()
    members = CSV_FILES.items() if members is None else members
    with ZipFile(buffer, "w", compression=compression) as archive:
        for filename, payload in members:
            archive.writestr(filename, payload)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="application/zip")


def valid_uploads():
    return {"letterboxd_zip": export_zip()}


def import_result(rating=5.0):
    return SimpleNamespace(
        user_history=pd.DataFrame(
            [
                {
                    "catalog_index": 8,
                    "rating": rating,
                    "has_rating": True,
                    "watched": True,
                    "in_watchlist": False,
                }
            ]
        ),
        expanded_movies=pd.DataFrame(),
        unresolved_movies=pd.DataFrame(),
    )


class LetterboxdImportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="importer",
            password="strong-cinema-password",
        )
        self.movie = Movie.objects.create(
            catalog_index=8,
            title="Arrival",
            year=2016,
        )

    def test_form_adapts_nested_case_insensitive_members(self):
        form = LetterboxdImportForm(data={}, files={"letterboxd_zip": export_zip(
            [("export/" + name.upper(), payload) for name, payload in CSV_FILES.items()]
        )})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(set(form.uploads_by_filename()), set(REQUIRED_FILENAMES))
        for name, upload in form.uploads_by_filename().items():
            self.assertEqual(upload.name, name)
            self.assertEqual(upload.read(), CSV_FILES[name])
        form.close_uploads()

    @patch("imports.views.run_letterboxd_import")
    @override_settings(IMPORT_RATE_LIMIT=10)
    def test_invalid_uploads_never_start_import_or_complete_onboarding(self, run_import):
        self.client.force_login(self.user)
        cases = [({}, "Choose the ZIP file downloaded from Letterboxd.")]
        for missing in REQUIRED_FILENAMES:
            cases.append(({"letterboxd_zip": export_zip(
                [(name, data) for name, data in CSV_FILES.items() if name != missing]
            )}, f"The archive is missing {missing}."))
        for files, error in cases:
            with self.subTest(error=error):
                response = self.client.post(reverse("imports:index"), files)
                self.assertContains(response, error)
                self.assertContains(response, 'role="alert"')
                self.assertTrue(response.context["form"].is_bound)
                run_import.assert_not_called()
                self.assertFalse(ImportJob.objects.filter(user=self.user).exists())
                self.user.profile.refresh_from_db()
                self.assertIsNone(self.user.profile.onboarding_completed_at)
                self.assertRedirects(self.client.get(reverse("core:home")), reverse("imports:index"))

    def test_page_has_one_native_labeled_zip_input(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("imports:index"))
        self.assertContains(response, 'type="file"', count=1)
        self.assertContains(response, 'id="letterboxd-zip" name="letterboxd_zip"')
        self.assertContains(response, 'for="letterboxd-zip"')
        self.assertContains(response, 'method="post" enctype="multipart/form-data"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, "Do not extract the archive.")
        self.assertNotContains(response, 'type="submit" disabled')
        self.assertNotContains(response, 'multiple')
        self.assertNotContains(response, 'data-file-slot')

    @patch("imports.views.run_letterboxd_import")
    def test_anonymous_upload_requires_login(self, run_import):
        response = self.client.post(reverse("imports:index"), valid_uploads())
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={reverse('imports:index')}")
        run_import.assert_not_called()

    @patch("imports.views.run_letterboxd_import")
    def test_upload_requires_csrf_token(self, run_import):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        response = client.post(reverse("imports:index"), valid_uploads())
        self.assertEqual(response.status_code, 403)
        run_import.assert_not_called()

    @patch("imports.services._process_transient_import")
    def test_successful_import_marks_user_ready(self, process_import):
        process_import.return_value = import_result()
        self.client.force_login(self.user)

        response = self.client.post(reverse("imports:index"), valid_uploads())

        self.assertRedirects(response, reverse("core:home"))
        self.user.profile.refresh_from_db()
        self.assertIsNotNone(self.user.profile.onboarding_completed_at)
        self.assertTrue(
            ImportJob.objects.filter(
                user=self.user,
                status=ImportJob.Status.COMPLETED,
            ).exists()
        )

    @patch("imports.services._process_transient_import")
    def test_uppercase_filenames_import_successfully(self, process_import):
        process_import.return_value = import_result()
        self.client.force_login(self.user)
        response = self.client.post(reverse("imports:index"), {
            "letterboxd_zip": export_zip([(name.upper(), data) for name, data in CSV_FILES.items()], name="EXPORT.ZIP"),
        })
        self.assertRedirects(response, reverse("core:home"))
        self.assertTrue(UserMovie.objects.filter(user=self.user, movie=self.movie).exists())

    @patch("imports.services._process_transient_import")
    def test_reimport_updates_without_duplicate_user_movies(self, process_import):
        process_import.side_effect = [import_result(4.5), import_result(5.0)]
        self.client.force_login(self.user)
        first = self.client.post(reverse("imports:index"), valid_uploads())
        self.assertRedirects(first, reverse("core:home"))
        original_pk = UserMovie.objects.get(user=self.user, movie=self.movie).pk
        page = self.client.get(reverse("imports:index"))
        self.assertContains(page, "Refresh your movie taste.")
        self.assertTrue(page.context["is_reimport"])
        second = self.client.post(reverse("imports:index"), valid_uploads())
        self.assertRedirects(second, reverse("core:home"))

        self.assertEqual(UserMovie.objects.filter(user=self.user).count(), 1)
        interaction = UserMovie.objects.get(user=self.user, movie=self.movie)
        self.assertEqual(interaction.pk, original_pk)
        self.assertEqual(str(interaction.rating), "5.0")
        self.assertEqual(ImportJob.objects.filter(user=self.user, status=ImportJob.Status.COMPLETED).count(), 2)

    @patch("imports.views.run_letterboxd_import")
    @patch("src.catalog.tmdb.TMDBClient")
    @patch("src.artifacts.storage.R2ArtifactStore.publish")
    @override_settings(IMPORT_RATE_LIMIT=3, IMPORT_RATE_WINDOW_SECONDS=900)
    def test_repeated_import_is_rejected_before_any_processing_or_mutation(
        self,
        publish_snapshot,
        tmdb_client,
        run_import,
    ):
        run_import.return_value = SimpleNamespace(job=SimpleNamespace(total_processed=1))
        self.client.force_login(self.user)
        url = reverse("imports:index")

        for _ in range(3):
            response = self.client.post(url, valid_uploads())
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse("core:home"))

        baseline = {
            "movies": Movie.objects.count(),
            "interactions": UserMovie.objects.count(),
            "jobs": ImportJob.objects.count(),
        }
        response = self.client.post(url, valid_uploads())

        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Too many import attempts", status_code=429)
        self.assertEqual(run_import.call_count, 3)
        tmdb_client.assert_not_called()
        publish_snapshot.assert_not_called()
        self.assertEqual(Movie.objects.count(), baseline["movies"])
        self.assertEqual(UserMovie.objects.count(), baseline["interactions"])
        self.assertEqual(ImportJob.objects.count(), baseline["jobs"])
