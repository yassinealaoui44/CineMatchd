import numpy as np


def build_user_preference_vector(
    movies,
    movie_matrix,
    positive_center=4.0
):
    rated_mask = (
        movies["has_rating"].fillna(False)
        & movies["rating"].notna()
    )

    ratings = (
        movies.loc[
            rated_mask,
            "rating"
        ]
        .to_numpy(dtype=float)
    )

    weights = np.maximum(
        ratings - positive_center,
        0
    )

    weight_total = weights.sum()

    if weight_total == 0:
        raise ValueError(
            "The user has no ratings above the positive center."
        )

    rated_vectors = movie_matrix[
        rated_mask.to_numpy()
    ]

    weighted_vectors = (
        rated_vectors.multiply(
            weights[:, np.newaxis]
        )
    )

    user_vector = (
        weighted_vectors.sum(axis=0)
        / weight_total
    )

    return np.asarray(
        user_vector
    )