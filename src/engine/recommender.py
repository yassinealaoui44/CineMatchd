import numpy as np

from sklearn.metrics.pairwise import cosine_similarity


def recommend_for_user(
    movies,
    movie_matrix,
    user_vector,
    n=10
):
    similarities = cosine_similarity(
        user_vector,
        movie_matrix
    ).ravel()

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

    candidate_positions = (
        np.flatnonzero(
            candidate_mask
        )
    )

    if len(candidate_positions) == 0:
        recommendations = (
            movies.iloc[[]][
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
            "preference_score"
        ] = []

        recommendations[
            "catalog_index"
        ] = []

        return recommendations

    candidate_scores = (
        similarities[
            candidate_positions
        ]
    )

    ranking = np.argsort(
        candidate_scores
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
        "preference_score"
    ] = similarities[
        top_positions
    ]

    recommendations[
        "catalog_index"
    ] = top_positions

    return recommendations.reset_index(
        drop=True
    )