from unittest.mock import Mock

from django.test import SimpleTestCase, TestCase

from .models import Movie
from .posters import repair_movie_poster, select_reliable_tmdb_match
from .presentation import movie_poster_url


class MoviePosterUrlTests(SimpleTestCase):
    def test_relative_tmdb_path_uses_requested_size(self):
        self.assertEqual(
            movie_poster_url("/poster.jpg", size="w342"),
            "https://image.tmdb.org/t/p/w342/poster.jpg",
        )

    def test_absolute_poster_url_is_reused(self):
        url = "https://cdn.example.com/poster.jpg"
        self.assertEqual(movie_poster_url(url), url)

    def test_missing_poster_returns_empty_string(self):
        self.assertEqual(movie_poster_url(""), "")
        self.assertEqual(movie_poster_url(None), "")


class PosterRepairTests(TestCase):
    def test_existing_poster_is_reused_without_tmdb_request(self):
        movie = Movie.objects.create(
            catalog_index=7,
            tmdb_id=100,
            title="Arrival",
            year=2016,
            poster_path="/arrival.jpg",
        )
        client = Mock()

        result = repair_movie_poster(movie, tmdb_client=client)

        self.assertEqual(result.status, "reused")
        client.search_movie.assert_not_called()
        client.get_movie_metadata.assert_not_called()
        self.assertEqual(movie.catalog_index, 7)

    def test_movie_with_tmdb_id_recovers_and_persists_poster(self):
        movie = Movie.objects.create(
            catalog_index=8,
            tmdb_id=101,
            title="Her",
            year=2013,
        )
        client = Mock()
        client.get_movie_metadata.return_value = {
            "tmdb_id": 101,
            "poster_path": "/her.jpg",
        }

        result = repair_movie_poster(movie, tmdb_client=client)

        movie.refresh_from_db()
        client.get_movie_metadata.assert_called_once_with(101)
        client.search_movie.assert_not_called()
        self.assertTrue(result.poster_recovered)
        self.assertEqual(movie.poster_path, "/her.jpg")
        self.assertEqual(movie.catalog_index, 8)

    def test_missing_tmdb_id_is_resolved_by_exact_title_and_year(self):
        movie = Movie.objects.create(
            catalog_index=9,
            title="The Father",
            year=2020,
        )
        client = Mock()
        client.search_movie.return_value = [
            {
                "id": 600354,
                "title": "The Father",
                "release_date": "2020-12-23",
            },
            {
                "id": 123,
                "title": "The Father",
                "release_date": "1996-01-01",
            },
        ]
        client.get_movie_metadata.return_value = {
            "tmdb_id": 600354,
            "poster_path": "/father.jpg",
            "year": 2020,
            "release_date": "2020-12-23",
        }

        result = repair_movie_poster(movie, tmdb_client=client)

        movie.refresh_from_db()
        client.search_movie.assert_called_once_with("The Father", year=2020)
        client.get_movie_metadata.assert_called_once_with(600354)
        self.assertTrue(result.poster_recovered)
        self.assertTrue(result.tmdb_id_resolved)
        self.assertEqual(movie.tmdb_id, 600354)
        self.assertEqual(movie.poster_path, "/father.jpg")
        self.assertEqual(movie.catalog_index, 9)

    def test_failed_lookup_falls_back_without_changing_movie(self):
        movie = Movie.objects.create(
            catalog_index=10,
            tmdb_id=102,
            title="No Poster",
            year=2001,
        )
        client = Mock()
        client.get_movie_metadata.side_effect = RuntimeError("TMDB unavailable")

        result = repair_movie_poster(movie, tmdb_client=client)

        movie.refresh_from_db()
        self.assertEqual(result.status, "error")
        self.assertFalse(result.poster_recovered)
        self.assertEqual(movie.poster_path, "")
        self.assertEqual(movie.catalog_index, 10)

    def test_title_match_with_wrong_year_is_not_accepted(self):
        match = select_reliable_tmdb_match(
            [{"id": 1, "title": "Dune", "release_date": "1984-12-14"}],
            title="Dune",
            year=2021,
        )

        self.assertIsNone(match)
