from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from imports.models import ImportJob
from movies.models import Movie

from .services import get_more_like_this as service_more_like_this
from .services import get_top_recommendations as service_top_recommendations
from .services import normalize_display_match_scores


User = get_user_model()


def recommendation(title="Arrival", poster_url=""):
    return SimpleNamespace(
        rank=1,
        catalog_index=1,
        title=title,
        year=2016,
        genres=["Science Fiction", "Drama"],
        directors=["Denis Villeneuve"],
        raw_score=0.82,
        display_match_score=92,
        poster_url=poster_url,
    )


class RecommendationViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="ready-user",
            password="strong-cinema-password",
        )
        self.movie = Movie.objects.create(
            catalog_index=12,
            title="Blade Runner 2049",
            year=2017,
        )

    def mark_ready(self):
        ImportJob.objects.create(
            user=self.user,
            status=ImportJob.Status.COMPLETED,
        )

    def test_user_cannot_access_recommendations_before_import(self):
        self.client.force_login(self.user)
        for url in (
            reverse("recommendations:top_ten"),
            reverse("recommendations:more_like_this"),
            reverse("recommendations:movie_autocomplete"),
        ):
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), reverse("imports:index"))

    @patch("recommendations.views.get_top_recommendations")
    def test_top_ten_endpoint_calls_recommendation_adapter(self, get_top):
        self.mark_ready()
        self.client.force_login(self.user)
        get_top.return_value = [recommendation()]

        response = self.client.get(reverse("recommendations:top_ten"))

        self.assertEqual(response.status_code, 200)
        get_top.assert_called_once_with(self.user, n=10)
        self.assertContains(response, "Arrival")
        self.assertContains(response, "Poster unavailable")
        self.assertContains(response, "92%")

    @patch("recommendations.views.get_top_recommendations")
    def test_top_ten_renders_stored_poster_without_template_errors(self, get_top):
        self.mark_ready()
        self.client.force_login(self.user)
        poster_url = "https://image.tmdb.org/t/p/w185/arrival.jpg"
        get_top.return_value = [recommendation(poster_url=poster_url)]

        response = self.client.get(reverse("recommendations:top_ten"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, poster_url)
        self.assertContains(response, "Arrival poster")

    @patch("recommendations.views.get_more_like_this")
    def test_more_like_this_endpoint_calls_contextual_adapter(self, get_more):
        self.mark_ready()
        self.client.force_login(self.user)
        get_more.return_value = [recommendation("Children of Men")]

        response = self.client.get(
            reverse("recommendations:more_like_this"),
            {"seed": self.movie.pk},
        )

        self.assertEqual(response.status_code, 200)
        get_more.assert_called_once_with(self.user, self.movie, n=10)
        self.assertContains(response, "Children of Men")

    @patch("recommendations.views.get_more_like_this")
    def test_more_like_this_uses_selected_movie_id_for_similar_titles(self, get_more):
        self.mark_ready()
        self.client.force_login(self.user)
        older = Movie.objects.create(catalog_index=20, title="Dune", year=1984)
        newer = Movie.objects.create(catalog_index=21, title="Dune", year=2021)
        get_more.return_value = []

        response = self.client.get(
            reverse("recommendations:more_like_this"),
            {"seed": newer.pk},
        )

        self.assertEqual(response.status_code, 200)
        get_more.assert_called_once_with(self.user, newer, n=10)
        self.assertContains(response, "Dune")
        self.assertContains(response, "2021")
        self.assertNotEqual(older.pk, newer.pk)

    def test_autocomplete_returns_partial_matches_years_and_identifiers(self):
        self.mark_ready()
        self.client.force_login(self.user)
        fellowship = Movie.objects.create(
            catalog_index=30,
            title="The Lord of the Rings: The Fellowship of the Ring",
            year=2001,
            poster_path="/fellowship.jpg",
        )
        towers = Movie.objects.create(
            catalog_index=31,
            title="The Lord of the Rings: The Two Towers",
            year=2002,
        )

        response = self.client.get(
            reverse("recommendations:movie_autocomplete"),
            {"q": "LORD OF THE RINGS"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()["results"]
        self.assertEqual([item["id"] for item in payload], [towers.pk, fellowship.pk])
        self.assertEqual(payload[0]["year"], 2002)
        self.assertEqual(payload[1]["catalog_index"], fellowship.catalog_index)
        self.assertEqual(
            payload[1]["poster_url"],
            "https://image.tmdb.org/t/p/w92/fellowship.jpg",
        )

    def test_autocomplete_prefers_exact_then_starts_with_matches(self):
        self.mark_ready()
        self.client.force_login(self.user)
        exact = Movie.objects.create(catalog_index=40, title="Lord", year=2010)
        starts_with = Movie.objects.create(
            catalog_index=41,
            title="Lord of War",
            year=2005,
        )
        contains = Movie.objects.create(
            catalog_index=42,
            title="The Lords of Salem",
            year=2012,
        )

        response = self.client.get(
            reverse("recommendations:movie_autocomplete"),
            {"q": "lord"},
        )

        result_ids = [item["id"] for item in response.json()["results"]]
        self.assertEqual(result_ids, [exact.pk, starts_with.pk, contains.pk])

    def test_autocomplete_requires_two_characters(self):
        self.mark_ready()
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("recommendations:movie_autocomplete"),
            {"q": "l"},
        )

        self.assertEqual(response.json(), {"results": []})


class RecommendationAdapterTests(TestCase):
    @patch("src.engine.recommender.recommend_for_user")
    @patch("src.engine.profile.build_user_preference_vector")
    @patch("recommendations.services._user_movies_and_artifacts")
    def test_top_ten_uses_metadata_matrix(
        self,
        user_movies_and_artifacts,
        build_vector,
        recommend,
    ):
        metadata_matrix = object()
        user_movies = pd.DataFrame([{"title": "Blade Runner 2049"}])
        user_vector = object()
        artifacts = SimpleNamespace(metadata_matrix=metadata_matrix)
        user_movies_and_artifacts.return_value = (user_movies, artifacts)
        build_vector.return_value = user_vector
        recommend.return_value = pd.DataFrame(
            [
                {"catalog_index": 1, "title": "Arrival", "year": 2016, "genres": [], "directors": [], "preference_score": .8},
                {"catalog_index": 2, "title": "Her", "year": 2013, "genres": [], "directors": [], "preference_score": .7},
            ]
        )

        items = service_top_recommendations(object(), n=10)

        build_vector.assert_called_once_with(user_movies, metadata_matrix)
        recommend.assert_called_once_with(
            user_movies,
            metadata_matrix,
            user_vector,
            n=10,
        )
        self.assertEqual(
            [(item.rank, item.catalog_index, item.title, item.score) for item in items],
            [(1, 1, "Arrival", 0.8), (2, 2, "Her", 0.7)],
        )
        self.assertEqual([item.raw_score for item in items], [0.8, 0.7])
        self.assertEqual([item.display_match_score for item in items], [95, 80])

    @patch("src.engine.contextual.recommend_more_like_this")
    @patch("src.engine.profile.build_user_preference_vector")
    @patch("recommendations.services._user_movies_and_artifacts")
    def test_more_like_this_uses_contextual_matrix_and_existing_engine(
        self,
        user_movies_and_artifacts,
        build_vector,
        recommend,
    ):
        contextual_matrix = object()
        user_movies = pd.DataFrame([{"title": "Blade Runner 2049"}])
        user_vector = object()
        artifacts = SimpleNamespace(
            contextual_matrix=contextual_matrix,
            movies=pd.DataFrame([{"title": "Blade Runner 2049"}]),
        )
        user_movies_and_artifacts.return_value = (user_movies, artifacts)
        build_vector.return_value = user_vector
        recommend.return_value = pd.DataFrame(
            [
                {"catalog_index": 2, "title": "Arrival", "year": 2016, "genres": [], "directors": [], "contextual_score": .7},
                {"catalog_index": 3, "title": "Her", "year": 2013, "genres": [], "directors": [], "contextual_score": .6},
            ]
        )

        items = service_more_like_this(
            object(),
            SimpleNamespace(catalog_index=0),
            n=10,
        )
        self.assertEqual([item.title for item in items], ["Arrival", "Her"])
        self.assertEqual([item.raw_score for item in items], [0.7, 0.6])
        self.assertEqual([item.display_match_score for item in items], [95, 80])

        build_vector.assert_called_once_with(user_movies, contextual_matrix)
        recommend.assert_called_once_with(
            "Blade Runner 2049",
            user_movies,
            contextual_matrix,
            user_vector,
            n=10,
        )

    @patch("src.engine.contextual.recommend_more_like_this")
    @patch("src.engine.profile.build_user_preference_vector")
    @patch("recommendations.services._user_movies_and_artifacts")
    def test_more_like_this_disambiguates_identical_titles_by_catalog_index(
        self,
        user_movies_and_artifacts,
        build_vector,
        recommend,
    ):
        contextual_matrix = object()
        user_movies = pd.DataFrame(
            [
                {"title": "Dune", "year": 1984},
                {"title": "Dune", "year": 2021},
            ]
        )
        artifacts = SimpleNamespace(
            contextual_matrix=contextual_matrix,
            movies=pd.DataFrame(
                [
                    {"title": "Dune", "year": 1984},
                    {"title": "Dune", "year": 2021},
                ]
            ),
        )
        user_movies_and_artifacts.return_value = (user_movies, artifacts)
        build_vector.return_value = object()
        recommend.return_value = pd.DataFrame()

        service_more_like_this(
            object(),
            SimpleNamespace(catalog_index=1),
            n=10,
        )

        seed_title, engine_movies = recommend.call_args.args[:2]
        self.assertEqual(seed_title, "Dune [catalog:1]")
        self.assertEqual(engine_movies.iloc[0]["title"], "Dune")
        self.assertEqual(engine_movies.iloc[1]["title"], seed_title)
        self.assertEqual(user_movies.iloc[1]["title"], "Dune")


class MatchScorePresentationTests(TestCase):
    def test_equal_scores_use_neutral_value_without_division_by_zero(self):
        self.assertEqual(
            normalize_display_match_scores([0.12, 0.12, 0.12]),
            [85, 85, 85],
        )

    def test_modes_are_normalized_independently_without_changing_raw_scores(self):
        top_ten_raw = [0.091, 0.080, 0.069]
        more_like_this_raw = [0.123, 0.108, 0.089]

        top_ten_display = normalize_display_match_scores(top_ten_raw)
        more_like_this_display = normalize_display_match_scores(more_like_this_raw)

        self.assertEqual(top_ten_raw, [0.091, 0.080, 0.069])
        self.assertEqual(more_like_this_raw, [0.123, 0.108, 0.089])
        self.assertEqual(top_ten_display[0], 95)
        self.assertEqual(top_ten_display[-1], 80)
        self.assertEqual(more_like_this_display[0], 95)
        self.assertEqual(more_like_this_display[-1], 80)
        self.assertTrue(all(80 <= score <= 95 for score in top_ten_display))
        self.assertTrue(all(80 <= score <= 95 for score in more_like_this_display))
