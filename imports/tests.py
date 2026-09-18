from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from library.models import UserMovie
from movies.models import Movie

from .forms import LetterboxdImportForm
from .models import ImportJob
from .services import run_letterboxd_import


User = get_user_model()


def csv_upload(name):
    return SimpleUploadedFile(
        name,
        b"Name,Year,Rating\nArrival,2016,5\n",
        content_type="text/csv",
    )


def valid_uploads():
    return {
        "ratings_file": csv_upload("ratings.csv"),
        "watched_file": csv_upload("watched.csv"),
        "watchlist_file": csv_upload("watchlist.csv"),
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

    def test_form_requires_all_three_named_csv_files(self):
        form = LetterboxdImportForm(
            data={},
            files={
                "ratings_file": csv_upload("ratings.csv"),
                "watched_file": csv_upload("reviews.csv"),
            },
        )
        self.assertFalse(form.is_valid())
        self.assertIn("watched_file", form.errors)
        self.assertIn("watchlist_file", form.errors)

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
    def test_reimport_updates_without_duplicate_user_movies(self, process_import):
        process_import.side_effect = [import_result(4.5), import_result(5.0)]

        run_letterboxd_import(
            self.user,
            {
                "ratings.csv": csv_upload("ratings.csv"),
                "watched.csv": csv_upload("watched.csv"),
                "watchlist.csv": csv_upload("watchlist.csv"),
            },
        )
        run_letterboxd_import(
            self.user,
            {
                "ratings.csv": csv_upload("ratings.csv"),
                "watched.csv": csv_upload("watched.csv"),
                "watchlist.csv": csv_upload("watchlist.csv"),
            },
        )

        self.assertEqual(UserMovie.objects.filter(user=self.user).count(), 1)
        interaction = UserMovie.objects.get(user=self.user, movie=self.movie)
        self.assertEqual(str(interaction.rating), "5.0")
