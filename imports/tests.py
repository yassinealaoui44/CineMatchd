from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils.datastructures import MultiValueDict

from library.models import UserMovie
from movies.models import Movie

from .forms import LetterboxdImportForm, REQUIRED_FILENAMES
from .models import ImportJob


User = get_user_model()


def csv_upload(name):
    return SimpleUploadedFile(
        name,
        b"Name,Year,Rating\nArrival,2016,5\n",
        content_type="text/csv",
    )


def valid_uploads():
    return {
        "letterboxd_files": [csv_upload(name) for name in REQUIRED_FILENAMES],
    }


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

    def test_form_maps_case_insensitive_filenames_to_original_uploads(self):
        uploads = [csv_upload(name.upper()) for name in reversed(REQUIRED_FILENAMES)]
        form = LetterboxdImportForm(
            data={},
            files=MultiValueDict({"letterboxd_files": uploads}),
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(set(form.uploads_by_filename()), set(REQUIRED_FILENAMES))
        for upload in uploads:
            self.assertIs(form.uploads_by_filename()[upload.name.lower()], upload)

    @patch("imports.views.run_letterboxd_import")
    def test_invalid_uploads_never_start_import_or_complete_onboarding(self, run_import):
        self.client.force_login(self.user)
        cases = [
            ([name for name in REQUIRED_FILENAMES if name != missing], [f"{missing} is still required."])
            for missing in REQUIRED_FILENAMES
        ] + [
            ([], [f"{name} is still required." for name in REQUIRED_FILENAMES]),
            (["reviews.csv", "watched.csv", "watchlist.csv"], ["Unexpected file: reviews.csv", "ratings.csv is still required."]),
            ([*REQUIRED_FILENAMES, "diary.csv"], ["Unexpected file: diary.csv"]),
            ([*REQUIRED_FILENAMES, "export.zip"], ["Unexpected file: export.zip"]),
            ([*REQUIRED_FILENAMES, "RATINGS.CSV"], ["Duplicate file: ratings.csv"]),
        ]
        for filenames, errors in cases:
            with self.subTest(filenames=filenames):
                response = self.client.post(reverse("imports:index"), {
                    "letterboxd_files": [csv_upload(name) for name in filenames],
                })
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].is_bound)
                for error in errors:
                    self.assertContains(response, error)
                self.assertContains(response, 'role="alert"')
                run_import.assert_not_called()
                self.assertFalse(ImportJob.objects.filter(user=self.user).exists())
                self.user.profile.refresh_from_db()
                self.assertIsNone(self.user.profile.onboarding_completed_at)
                self.assertRedirects(self.client.get(reverse("core:home")), reverse("imports:index"))

    @patch("imports.views.run_letterboxd_import")
    def test_every_file_is_validated_even_when_the_last_file_is_valid(self, run_import):
        self.client.force_login(self.user)
        for empty_name in REQUIRED_FILENAMES:
            with self.subTest(empty_name=empty_name):
                uploads = [
                    SimpleUploadedFile(empty_name, b""),
                    *[csv_upload(name) for name in REQUIRED_FILENAMES if name != empty_name],
                ]
                response = self.client.post(reverse("imports:index"), {"letterboxd_files": uploads})
                self.assertContains(response, "The submitted file is empty.")
                run_import.assert_not_called()

    def test_page_has_one_native_labeled_multiple_file_input(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("imports:index"))
        self.assertContains(response, 'type="file"', count=1)
        self.assertContains(response, 'id="letterboxd-files" name="letterboxd_files"')
        self.assertContains(response, 'multiple required')
        self.assertContains(response, 'for="letterboxd-files"')
        self.assertContains(response, 'method="post" enctype="multipart/form-data"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, 'type="submit" disabled')
        for name in REQUIRED_FILENAMES:
            self.assertContains(response, f'data-file-slot="{name}"')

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
            "letterboxd_files": [csv_upload(name.upper()) for name in REQUIRED_FILENAMES],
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
