import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from src.features.metadata import (
    normalize_feature_token,
    build_metadata_soup,
    build_context_feature_weights,
    vectorize_movie,
)


def test_normalize_feature_token():
    assert (
        normalize_feature_token("Science Fiction")
        == "science_fiction"
    )

    assert (
        normalize_feature_token("Christopher Nolan")
        == "christopher_nolan"
    )


def test_build_metadata_soup():
    movie = {
        "genres": [
            "Science Fiction",
            "Drama",
        ],
        "keywords": [
            "Artificial Intelligence",
        ],
        "directors": [
            "Christopher Nolan",
        ],
        "cast": [
            "Actor One",
            "Actor Two",
        ],
    }

    soup = build_metadata_soup(movie)

    assert "genre_science_fiction" in soup
    assert "genre_drama" in soup

    assert (
        "keyword_artificial_intelligence"
        in soup
    )

    assert (
        "director_christopher_nolan"
        in soup
    )

    assert "actor_actor_one" in soup
    assert "actor_actor_two" in soup


def test_cast_is_limited_to_ten():
    movie = {
        "genres": [],
        "keywords": [],
        "directors": [],
        "cast": [
            f"Actor {number}"
            for number in range(15)
        ],
    }

    soup = build_metadata_soup(movie)

    actor_tokens = [
        token
        for token in soup.split()
        if token.startswith("actor_")
    ]

    assert len(actor_tokens) == 10


def test_context_feature_weights():
    features = np.array(
        [
            "genre_drama",
            "keyword_mafia",
            "director_martin_scorsese",
            "actor_robert_de_niro",
        ]
    )

    weights = build_context_feature_weights(
        features
    )

    assert weights[0] == 1.0
    assert weights[1] == 1.0

    assert np.isclose(
        weights[2],
        np.sqrt(0.8),
    )

    assert np.isclose(
        weights[3],
        np.sqrt(0.4),
    )


def test_vectorize_movie():
    training_soups = [
        (
            "genre_crime keyword_mafia "
            "director_martin_scorsese "
            "actor_robert_de_niro"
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

    vectorizer.fit(training_soups)

    feature_names = (
        vectorizer.get_feature_names_out()
    )

    movie = {
        "genres": ["Crime"],
        "keywords": ["Mafia"],
        "directors": ["Martin Scorsese"],
        "cast": ["Robert De Niro"],
    }

    (
        soup,
        metadata_vector,
        contextual_vector,
    ) = vectorize_movie(
        movie,
        vectorizer,
        feature_names,
    )

    assert "genre_crime" in soup

    assert metadata_vector.shape == (
        1,
        len(feature_names),
    )

    assert contextual_vector.shape == (
        1,
        len(feature_names),
    )

    assert metadata_vector.nnz > 0
    assert contextual_vector.nnz > 0