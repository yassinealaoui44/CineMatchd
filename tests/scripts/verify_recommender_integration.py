import inspect
import numpy as np

from src.artifacts.loader import load_recommender_artifacts
from src.engine.profile import build_user_preference_vector
from src.engine.recommender import recommend_for_user
from src.engine.contextual import recommend_more_like_this


SEED_INDEX = 5652


# --------------------------------------------------
# 1. Load the REAL current CineMatchd snapshot
# --------------------------------------------------

artifacts = load_recommender_artifacts()

movies = artifacts.movies.copy()

print("=== CATALOG ===")
print("Source:", artifacts.source)
print("Movies:", len(movies))
print("Metadata:", artifacts.metadata_matrix.shape)
print("Contextual:", artifacts.contextual_matrix.shape)


# --------------------------------------------------
# 2. Verify the dynamically added movie
# --------------------------------------------------

seed = movies.iloc[SEED_INDEX]

print("\n=== DYNAMIC MOVIE ===")
print("Index:", SEED_INDEX)
print("Title:", seed["title"])
print("TMDB ID:", seed["tmdb_id"])

assert seed["title"] == "The Dreyfus Affair"

assert (
    artifacts.metadata_matrix[
        SEED_INDEX
    ].nnz > 0
)

assert (
    artifacts.contextual_matrix[
        SEED_INDEX
    ].nnz > 0
)

print("Metadata vector: OK")
print("Contextual vector: OK")


# --------------------------------------------------
# 3. Create a temporary test user
# --------------------------------------------------
#
# We don't modify the catalog on disk.
# This is only an in-memory user profile.

movies["rating"] = np.nan
movies["has_rating"] = False
movies["watched"] = False
movies["in_watchlist"] = False


# Find some existing movies that have usable
# metadata vectors.

valid_indices = np.flatnonzero(
    artifacts.metadata_matrix.getnnz(
        axis=1
    ) > 0
)

# Don't use our dynamic movie as part of the
# user's taste profile.
valid_indices = valid_indices[
    valid_indices != SEED_INDEX
]

liked_indices = valid_indices[:10]

movies.loc[
    liked_indices,
    "rating"
] = 5.0

movies.loc[
    liked_indices,
    "has_rating"
] = True

movies.loc[
    liked_indices,
    "watched"
] = True


# --------------------------------------------------
# 4. FOR YOU TEST
# --------------------------------------------------

user_vector = build_user_preference_vector(
    movies,
    artifacts.metadata_matrix,
)

print("\n=== FOR YOU ===")
print(
    "User vector:",
    user_vector.shape,
)

eligible_mask = (
    ~movies["watched"]
    .fillna(False)
    .to_numpy()
    &
    (
        artifacts.metadata_matrix
        .getnnz(axis=1)
        > 0
    )
)

eligible_count = int(
    eligible_mask.sum()
)

recommendations = recommend_for_user(
    movies,
    artifacts.metadata_matrix,
    user_vector,
    n=eligible_count,
)


dynamic_match = recommendations[
    recommendations["catalog_index"]
    == SEED_INDEX
]

assert not dynamic_match.empty

print(
    "PASS: The Dreyfus Affair was "
    "successfully scored by For You."
)

print(
    dynamic_match[
        [
            "title",
            "catalog_index",
            "preference_score",
        ]
    ]
)


# --------------------------------------------------
# 5. Prepare contextual user vector
# --------------------------------------------------

contextual_user_vector = (
    build_user_preference_vector(
        movies,
        artifacts.contextual_matrix,
    )
)

assert (
    contextual_user_vector.shape[1]
    ==
    artifacts.contextual_matrix.shape[1]
)

print("\n=== CONTEXTUAL VECTOR ===")
print(
    "Shape:",
    contextual_user_vector.shape,
)

print(
    "Dynamic movie contextual nnz:",
    artifacts.contextual_matrix[
        SEED_INDEX
    ].nnz,
)


# --------------------------------------------------
# 6. Show production More Like This signature
# --------------------------------------------------

print(
    "\n=== MORE LIKE THIS SIGNATURE ==="
)

print(
    inspect.signature(
        recommend_more_like_this
    )
)
# --------------------------------------------------
# 7. MORE LIKE THIS TEST
# --------------------------------------------------

print("\n=== MORE LIKE THIS ===")

seed_title = "The Dreyfus Affair"

more_like_this = recommend_more_like_this(
    seed_title=seed_title,
    movies=movies,
    movie_matrix=artifacts.contextual_matrix,
    user_vector=contextual_user_vector,
    n=10,
    seed_weight=0.8,
)

print(
    more_like_this[
        [
            "title",
            "year",
            "catalog_index",
        ]
    ]
)


# --------------------------------------------------
# 8. Validation
# --------------------------------------------------

assert len(more_like_this) > 0

assert (
    seed_title
    not in more_like_this["title"].tolist()
)

assert (
    more_like_this["catalog_index"]
    .between(
        0,
        len(movies) - 1,
    )
    .all()
)

print(
    "\nPASS: The dynamically added movie "
    "works as a More Like This seed."
)