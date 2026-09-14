import numpy as np

from sklearn.preprocessing import normalize
from sklearn.metrics.pairwise import cosine_similarity


def recommend_more_like_this(
    seed_title,
    movies,
    movie_matrix,
    user_vector,
    n=10,
    seed_weight=0.80
):
    seed_matches = np.flatnonzero(
        (movies["title"] == seed_title).to_numpy()
    )

    if len(seed_matches) == 0:
        raise ValueError(
            f"Movie not found: {seed_title}"
        )

    seed_position = seed_matches[0]

    seed_vector = movie_matrix[
        seed_position
    ]

    seed_normalized = normalize(
        seed_vector
    ).toarray()

    user_normalized = normalize(
        user_vector
    )

    user_weight = (
        1 - seed_weight
    )

    contextual_vector = (
        seed_weight
        * seed_normalized
        +
        user_weight
        * user_normalized
    )

    contextual_vector = normalize(
        contextual_vector
    )

    contextual_scores = (
        cosine_similarity(
            contextual_vector,
            movie_matrix
        )
        .ravel()
    )

    seed_scores = (
        cosine_similarity(
            seed_vector,
            movie_matrix
        )
        .ravel()
    )

    user_scores = (
        cosine_similarity(
            user_vector,
            movie_matrix
        )
        .ravel()
    )

    watched_mask = (
        movies["watched"]
        .fillna(False)
        .astype(bool)
        .to_numpy()
    )

    has_features = (
        movie_matrix.getnnz(axis=1) > 0
    )

    candidate_mask = (
        ~watched_mask
        & has_features
    )

    candidate_mask[
        seed_position
    ] = False

    candidate_positions = np.flatnonzero(
        candidate_mask
    )

    ranking = np.argsort(
        contextual_scores[
            candidate_positions
        ]
    )[::-1]

    top_positions = (
        candidate_positions[
            ranking[:n]
        ]
    )

    recommendations = (
        movies.iloc[
            top_positions
        ][
            [
                "title",
                "year",
                "genres",
                "directors",
                "in_watchlist"
            ]
        ]
        .copy()
    )

    recommendations[
        "contextual_score"
    ] = contextual_scores[
        top_positions
    ]

    recommendations[
        "seed_similarity"
    ] = seed_scores[
        top_positions
    ]

    recommendations[
        "user_similarity"
    ] = user_scores[
        top_positions
    ]

    recommendations[
        "catalog_index"
    ] = top_positions

    return recommendations.reset_index(
        drop=True
    )