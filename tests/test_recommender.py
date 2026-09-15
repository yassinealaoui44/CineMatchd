from src.engine.profile import build_user_preference_vector
from src.engine.recommender import recommend_for_user
from src.engine.contextual import recommend_more_like_this

from src.artifacts.loader import load_recommender_artifacts
from src.artifacts.movies import (
    split_catalog_and_user_history,
    build_user_movies
)


# --------------------------------------------------
# 1. Load shared recommendation artifacts
# --------------------------------------------------

artifacts = load_recommender_artifacts()


# --------------------------------------------------
# 2. Separate catalog data from user-specific data
# --------------------------------------------------

movies_catalog, user_history = (
    split_catalog_and_user_history(
        artifacts.movies
    )
)


# --------------------------------------------------
# 3. Rebuild a temporary user-specific movie view
# --------------------------------------------------

user_movies = build_user_movies(
    movies_catalog,
    user_history
)


print("Catalog:")
print(movies_catalog.shape)

print("\nUser history:")
print(user_history.shape)

print("\nMerged user movies:")
print(user_movies.shape)

watched_count = (
    user_history["watched"]
    .fillna(False)
    .astype(bool)
    .sum()
)

print("Watched movies:", watched_count)

rated_count = (
    user_history["has_rating"]
    .fillna(False)
    .astype(bool)
    .sum()
)

print("Rated movies:", rated_count)

watchlist_count = (
    user_history["in_watchlist"]
    .fillna(False)
    .astype(bool)
    .sum()
)

print("Watchlist movies:", watchlist_count)
# --------------------------------------------------
# 4. Test global For You recommender
# --------------------------------------------------

def test_recommend_for_user():

    user_profile = (
        build_user_preference_vector(
            user_movies,
            artifacts.metadata_matrix
        )
    )

    recommendations = (
        recommend_for_user(
            user_movies,
            artifacts.metadata_matrix,
            user_profile,
            n=10
        )
    )

    print("\nFor You recommendations:")
    print(recommendations)

    assert user_profile.shape == (
        1,
        artifacts.metadata_matrix.shape[1]
    )

    assert len(recommendations) == 10

    assert not recommendations[
        "catalog_index"
    ].isin(
        user_movies.loc[
            user_movies["watched"],
            "catalog_index"
        ]
    ).any()


# --------------------------------------------------
# 5. Test contextual More Like This recommender
# --------------------------------------------------

def test_recommend_more_like_this():

    seed_movie = "A Bronx Tale"

    context_user_profile = (
        build_user_preference_vector(
            user_movies,
            artifacts.contextual_matrix
        )
    )

    more_like_this = (
        recommend_more_like_this(
            seed_movie,
            user_movies,
            artifacts.contextual_matrix,
            context_user_profile,
            n=10
        )
    )

    print(
        "\nMore like:",
        seed_movie
    )

    print(more_like_this)

    assert context_user_profile.shape == (
        1,
        artifacts.contextual_matrix.shape[1]
    )

    assert len(more_like_this) == 10

    assert seed_movie not in (
        more_like_this["title"].values
    )