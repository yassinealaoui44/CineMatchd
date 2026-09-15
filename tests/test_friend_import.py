from pathlib import Path

from src.artifacts.loader import (
    load_recommender_artifacts
)

from src.artifacts.movies import (
    split_catalog_and_user_history,
    build_user_movies
)

from src.importers.letterboxd import (
    import_letterboxd_user
)

from src.engine.profile import (
    build_user_preference_vector
)

from src.engine.recommender import (
    recommend_for_user
)


PROJECT_ROOT = (
    Path(__file__)
    .resolve()
    .parents[1]
)


# Load shared CineMatch data
artifacts = load_recommender_artifacts()


# We only want the shared catalog,
# not your original personal history
movies_catalog, _ = (
    split_catalog_and_user_history(
        artifacts.movies
    )
)


# Friend's raw Letterboxd export
friend_export = (
    PROJECT_ROOT
    / "data"
    / "test_users"
    / "Taha_test"
)

print("\nFriend export path:")
print(friend_export)

print("\nFolder exists:")
print(friend_export.exists())

if friend_export.exists():
    print("\nFiles found:")
    for file in friend_export.iterdir():
        print(file.name)
# Import and match friend history
friend_history, unmatched = (
    import_letterboxd_user(
        friend_export,
        movies_catalog
    )
)


print(
    "\nMatched interactions:",
    len(friend_history)
)

print(
    "Unmatched movies:",
    len(unmatched)
)


print(
    "\nUnmatched sample:"
)

print(
    unmatched[
        [
            "title",
            "year"
        ]
    ].head(20)
)


# Build full user-specific catalog view
friend_movies = build_user_movies(
    movies_catalog,
    friend_history
)


print(
    "\nWatched:",
    friend_movies[
        "watched"
    ].fillna(False).sum()
)

print(
    "Rated:",
    friend_movies[
        "has_rating"
    ].fillna(False).sum()
)

print(
    "Watchlist:",
    friend_movies[
        "in_watchlist"
    ].fillna(False).sum()
)


# Build friend's global taste vector
friend_profile = (
    build_user_preference_vector(
        friend_movies,
        artifacts.metadata_matrix
    )
)


print(
    "\nFriend profile:",
    friend_profile.shape
)


# Generate For You
friend_recommendations = (
    recommend_for_user(
        friend_movies,
        artifacts.metadata_matrix,
        friend_profile,
        n=10
    )
)


print(
    "\n=== MOVIES FOR tahtoh mol thon ==="
)

print(
    friend_recommendations
)