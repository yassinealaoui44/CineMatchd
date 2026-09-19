import os
import time

import requests
from dotenv import load_dotenv


BASE_URL = "https://api.themoviedb.org/3"


class TMDBClient:
    """
    Small TMDB API client used by CineMatchd.

    Responsibilities:
    - search for an unknown movie
    - resolve it to a TMDB ID
    - fetch the metadata needed by CineMatchd
    """

    def __init__(
        self,
        token=None,
        api_key=None,
        timeout=30,
        retries=3,
    ):
        if os.getenv("CINEMATCHD_LOAD_DOTENV", "True").lower() not in {"false", "0", "no", "off"}:
            load_dotenv()

        self.token = (
            token
            or os.getenv("TMDB_API_READ_TOKEN")
            or os.getenv("TMDB_TOKEN")
        )

        self.api_key = (
            api_key
            or os.getenv("TMDB_API_KEY")
        )

        if not self.token and not self.api_key:
            raise RuntimeError(
                "No TMDB credentials found. "
                "Set TMDB_API_READ_TOKEN or "
                "TMDB_API_KEY in .env."
            )

        self.timeout = timeout
        self.retries = retries

        self.headers = {
            "accept": "application/json",
        }

        if self.token:
            self.headers["Authorization"] = (
                f"Bearer {self.token}"
            )

    def _get(
        self,
        endpoint,
        params=None,
    ):
        """
        Perform one GET request against TMDB.
        """
        url = BASE_URL + endpoint

        request_params = dict(params or {})

        # API-key fallback when a Bearer token is
        # not available.
        if not self.token:
            request_params["api_key"] = self.api_key

        for attempt in range(self.retries):
            try:
                response = requests.get(
                    url,
                    headers=self.headers,
                    params=request_params,
                    timeout=self.timeout,
                )
            except requests.RequestException as error:
                # Request exceptions can contain the API key in the URL.
                raise RuntimeError(f"TMDB request failed ({type(error).__name__}).") from None

            if response.status_code == 200:
                return response.json()

            if response.status_code == 429:
                wait_time = int(
                    response.headers.get(
                        "Retry-After",
                        2,
                    )
                )

                time.sleep(wait_time)
                continue

            if response.status_code >= 500:
                time.sleep(2 ** attempt)
                continue

            raise RuntimeError(
                f"TMDB error "
                f"{response.status_code}."
            )

        raise RuntimeError(
            f"TMDB request failed after "
            f"{self.retries} attempts."
        )

    def search_movie(
        self,
        title,
        year=None,
    ):
        """
        Search TMDB for a movie.

        Returns the raw TMDB search results.
        """
        if not title:
            raise ValueError(
                "Movie title cannot be empty."
            )

        params = {
            "query": title,
            "include_adult": False,
            "language": "en-US",
        }

        if year is not None:
            params["year"] = int(year)

        data = self._get(
            "/search/movie",
            params=params,
        )

        return data.get("results", [])

    def resolve_movie(
        self,
        title,
        year=None,
    ):
        """
        Resolve a title/year pair to the most likely
        TMDB movie.

        Returns:
            dict | None
        """
        results = self.search_movie(
            title=title,
            year=year,
        )

        if not results:
            return None

        # Because we send the year to TMDB when it is
        # available, the first result is normally the
        # strongest candidate.
        return results[0]

    def get_movie_metadata(
        self,
        tmdb_id,
    ):
        """
        Fetch the complete metadata CineMatchd needs.
        """
        data = self._get(
            f"/movie/{int(tmdb_id)}",
            params={
                "language": "en-US",
                "append_to_response":
                    "credits,keywords",
            },
        )

        return self._parse_movie_metadata(data)

    @staticmethod
    def _parse_movie_metadata(data):
        """
        Convert TMDB's JSON structure into CineMatchd's
        standard movie representation.
        """
        credits = data.get("credits", {})
        keywords_data = data.get(
            "keywords",
            {},
        )

        directors = [
            person.get("name")
            for person in credits.get(
                "crew",
                [],
            )
            if (
                person.get("job")
                == "Director"
                and person.get("name")
            )
        ]

        cast = [
            person.get("name")
            for person in credits.get(
                "cast",
                [],
            )[:10]
            if person.get("name")
        ]

        keywords = [
            keyword.get("name")
            for keyword
            in keywords_data.get(
                "keywords",
                [],
            )
            if keyword.get("name")
        ]

        genres = [
            genre.get("name")
            for genre in data.get(
                "genres",
                [],
            )
            if genre.get("name")
        ]

        release_date = (
            data.get("release_date")
            or None
        )

        year = None

        if (
            release_date
            and len(release_date) >= 4
        ):
            try:
                year = int(
                    release_date[:4]
                )
            except ValueError:
                year = None

        return {
            "tmdb_id": data.get("id"),
            "title": data.get("title"),
            "original_title":
                data.get("original_title"),
            "year": year,
            "release_date": release_date,
            "genres": genres,
            "keywords": keywords,
            "directors": directors,
            "cast": cast,
            "overview": data.get(
                "overview"
            ),
            "runtime": data.get(
                "runtime"
            ),
            "original_language":
                data.get(
                    "original_language"
                ),
            "popularity": data.get(
                "popularity"
            ),
            "vote_average": data.get(
                "vote_average"
            ),
            "vote_count": data.get(
                "vote_count"
            ),
            "status": data.get(
                "status"
            ),
            "tagline": data.get(
                "tagline"
            ),
            "imdb_id": data.get(
                "imdb_id"
            ),
            "poster_path": data.get(
                "poster_path"
            ),
            "backdrop_path": data.get(
                "backdrop_path"
            ),
            "production_companies": [
                company.get("name")
                for company
                in data.get(
                    "production_companies",
                    [],
                )
                if company.get("name")
            ],
            "production_countries": [
                country.get(
                    "iso_3166_1"
                )
                for country
                in data.get(
                    "production_countries",
                    [],
                )
                if country.get(
                    "iso_3166_1"
                )
            ],
            "catalog_source":
                "tmdb_dynamic",
        }

    def resolve_and_fetch(
        self,
        title,
        year=None,
    ):
        """
        Convenience method:

        Letterboxd title/year
              ↓
        TMDB search
              ↓
        TMDB ID
              ↓
        complete CineMatchd metadata
        """
        match = self.resolve_movie(
            title=title,
            year=year,
        )

        if match is None:
            return None

        return self.get_movie_metadata(
            match["id"]
        )
