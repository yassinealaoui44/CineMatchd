import numpy as np
import pandas as pd

from scipy.sparse import csr_matrix

from sklearn.feature_extraction.text import (
    TfidfVectorizer,
)

from src.catalog.expansion import (
    append_movie_to_catalog,
    validate_catalog_alignment,
)


def build_test_artifacts():
    soups = [
        (
            "genre_crime "
            "keyword_mafia "
            "director_martin_scorsese"
        ),
        (
            "genre_science_fiction "
            "keyword_space "
            "director_christopher_nolan"
        ),
    ]

    vectorizer = TfidfVectorizer(
        tokenizer=str.split,
        preprocessor=None,
        token_pattern=None,
        lowercase=False,
    )

    metadata_matrix = (
        vectorizer.fit_transform(soups)
        .tocsr()
    )

    feature_names = (
        vectorizer.get_feature_names_out()
    )

    # For this unit test the dimensions matter;
    # contextual weighting itself is already
    # tested in test_metadata_features.py.
    contextual_matrix = (
        metadata_matrix.copy()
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

    return (
        movies,
        metadata_matrix,
        contextual_matrix,
        vectorizer,
        feature_names,
    )


def test_append_movie_increases_all_rows():
    (
        movies,
        metadata_matrix,
        contextual_matrix,
        vectorizer,
        feature_names,
    ) = build_test_artifacts()

    new_movie = {
        "tmdb_id": 300,
        "title": "Movie C",
        "year": 2024,
        "genres": ["Crime"],
        "keywords": ["Mafia"],
        "directors": ["Martin Scorsese"],
        "cast": [],
    }

    result = append_movie_to_catalog(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        vectorizer=vectorizer,
        feature_names=feature_names,
        movie=new_movie,
    )

    assert len(result.movies) == 3

    assert (
        result.metadata_matrix.shape[0]
        == 3
    )

    assert (
        result.contextual_matrix.shape[0]
        == 3
    )

    assert result.catalog_index == 2

    assert (
        result.movies.iloc[2]["tmdb_id"]
        == 300
    )


def test_new_catalog_index_matches_row():
    (
        movies,
        metadata_matrix,
        contextual_matrix,
        vectorizer,
        feature_names,
    ) = build_test_artifacts()

    movie = {
        "tmdb_id": 999,
        "title": "New Movie",
        "genres": ["Crime"],
        "keywords": ["Mafia"],
        "directors": [],
        "cast": [],
    }

    result = append_movie_to_catalog(
        movies,
        metadata_matrix,
        contextual_matrix,
        vectorizer,
        feature_names,
        movie,
    )

    index = result.catalog_index

    assert index == 2

    assert (
        result.movies.iloc[index][
            "catalog_index"
        ]
        == index
    )


def test_duplicate_tmdb_movie_rejected():
    (
        movies,
        metadata_matrix,
        contextual_matrix,
        vectorizer,
        feature_names,
    ) = build_test_artifacts()

    duplicate_movie = {
        "tmdb_id": 100,
        "title": "Duplicate",
        "genres": ["Crime"],
        "keywords": ["Mafia"],
        "directors": [],
        "cast": [],
    }

    try:
        append_movie_to_catalog(
            movies,
            metadata_matrix,
            contextual_matrix,
            vectorizer,
            feature_names,
            duplicate_movie,
        )

    except ValueError as error:
        assert "already exists" in str(error)

    else:
        raise AssertionError(
            "Duplicate TMDB movie was accepted."
        )


def test_alignment_validation():
    movies = pd.DataFrame(
        {
            "catalog_index": [0, 1],
        }
    )

    metadata_matrix = csr_matrix(
        np.zeros((2, 5))
    )

    contextual_matrix = csr_matrix(
        np.zeros((2, 5))
    )

    assert validate_catalog_alignment(
        movies,
        metadata_matrix,
        contextual_matrix,
    )