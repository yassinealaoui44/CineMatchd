import numpy as np
import pandas as pd

from sklearn.feature_extraction.text import (
    TfidfVectorizer,
)

from src.artifacts.loader import (
    RecommenderArtifacts,
)
from src.services.import_service import (
    resolve_unmatched_movies,
)


class FakeTMDBClient:

    def resolve_and_fetch(
        self,
        title,
        year=None,
    ):
        if title == "Unknown Movie":
            return {
                "tmdb_id": 300,
                "title": "Unknown Movie",
                "year": 2024,
                "genres": ["Crime"],
                "keywords": ["Mafia"],
                "directors": [
                    "Martin Scorsese"
                ],
                "cast": [],
                "catalog_source":
                    "tmdb_dynamic",
            }

        return None


def build_test_artifacts():

    soups = [
        (
            "genre_crime "
            "keyword_mafia "
            "director_martin_scorsese"
        ),
        (
            "genre_drama "
            "keyword_family"
        ),
    ]

    vectorizer = TfidfVectorizer(
        tokenizer=str.split,
        preprocessor=None,
        token_pattern=None,
        lowercase=False,
    )

    metadata_matrix = (
        vectorizer
        .fit_transform(soups)
        .tocsr()
    )

    feature_names = (
        vectorizer
        .get_feature_names_out()
    )

    movies = pd.DataFrame(
        [
            {
                "catalog_index": 0,
                "tmdb_id": 100,
                "title": "Movie A",
            },
            {
                "catalog_index": 1,
                "tmdb_id": 200,
                "title": "Movie B",
            },
        ]
    )

    return RecommenderArtifacts(
        movies=movies,
        metadata_matrix=
            metadata_matrix,
        contextual_matrix=
            metadata_matrix.copy(),
        vectorizer=vectorizer,
        feature_names=
            feature_names,
        source="test",
        snapshot_id=None,
    )


def test_unmatched_movie_is_expanded(
    tmp_path,
):
    artifacts = (
        build_test_artifacts()
    )

    user_history = pd.DataFrame(
        [
            {
                "catalog_index": 0,
                "rating": 5.0,
                "has_rating": True,
                "watched": True,
                "in_watchlist": False,
            }
        ]
    )

    unmatched_movies = pd.DataFrame(
        [
            {
                "title":
                    "Unknown Movie",
                "year": 2024,
                "rating": 4.5,
                "has_rating": True,
                "watched": True,
                "in_watchlist": False,
            }
        ]
    )

    result = (
        resolve_unmatched_movies(
            user_history=
                user_history,
            unmatched_movies=
                unmatched_movies,
            artifacts=artifacts,
            tmdb_client=
                FakeTMDBClient(),
            snapshot_root=
                tmp_path
                / "snapshots",
        )
    )

    assert (
        result.initial_catalog_size
        == 2
    )

    assert (
        result.final_catalog_size
        == 3
    )

    assert len(
        result.expanded_movies
    ) == 1

    assert len(
        result.unresolved_movies
    ) == 0

    assert (
        result.user_history[
            "catalog_index"
        ].tolist()
        == [0, 2]
    )

    assert (
        result.user_history.iloc[
            1
        ]["rating"]
        == 4.5
    )

    assert result.snapshot_id is not None