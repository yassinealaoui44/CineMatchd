from src.artifacts.loader import load_recommender_artifacts
from src.artifacts.store import save_catalog_snapshot
from src.catalog.tmdb import TMDBClient
from src.catalog.expansion import expand_movie_from_tmdb


# --------------------------------------------------
# 1. Load the REAL CineMatchd artifacts
# --------------------------------------------------

artifacts = load_recommender_artifacts()

print("=== BEFORE ===")
print("Source:", artifacts.source)
print("Snapshot:", artifacts.snapshot_id)
print("Movies:", len(artifacts.movies))
print("Metadata:", artifacts.metadata_matrix.shape)
print("Contextual:", artifacts.contextual_matrix.shape)


# --------------------------------------------------
# 2. Choose a movie that is NOT currently known
# --------------------------------------------------

title = "The Dreyfus Affair"
year = 1899

tmdb = TMDBClient()


# --------------------------------------------------
# 3. Expand the real catalog
# --------------------------------------------------

result = expand_movie_from_tmdb(
    tmdb_client=tmdb,
    movies=artifacts.movies,
    metadata_matrix=artifacts.metadata_matrix,
    contextual_matrix=artifacts.contextual_matrix,
    vectorizer=artifacts.vectorizer,
    feature_names=artifacts.feature_names,
    title=title,
    year=year,
)

if result is None:
    raise RuntimeError("TMDB could not resolve the movie.")

print("\n=== EXPANSION ===")
print("Title:", result.movie["title"])
print("TMDB ID:", result.movie["tmdb_id"])
print("catalog_index:", result.catalog_index)

print(
    "Movies:",
    len(result.movies),
)

print(
    "Metadata:",
    result.metadata_matrix.shape,
)

print(
    "Contextual:",
    result.contextual_matrix.shape,
)


# --------------------------------------------------
# 4. Save the resulting REAL snapshot
# --------------------------------------------------

snapshot_id = save_catalog_snapshot(
    movies=result.movies,
    metadata_matrix=result.metadata_matrix,
    contextual_matrix=result.contextual_matrix,
    feature_names=artifacts.feature_names,
)

print("\nSaved snapshot:", snapshot_id)


# --------------------------------------------------
# 5. Reload from disk
# --------------------------------------------------

reloaded = load_recommender_artifacts()

print("\n=== AFTER RELOAD ===")
print("Source:", reloaded.source)
print("Snapshot:", reloaded.snapshot_id)
print("Movies:", len(reloaded.movies))
print("Metadata:", reloaded.metadata_matrix.shape)
print("Contextual:", reloaded.contextual_matrix.shape)


# --------------------------------------------------
# 6. Verify the movie survived
# --------------------------------------------------

match = reloaded.movies[
    reloaded.movies["tmdb_id"]
    == result.movie["tmdb_id"]
]

assert len(match) == 1

saved_index = int(
    match.iloc[0]["catalog_index"]
)

assert saved_index == result.catalog_index

assert (
    reloaded.metadata_matrix.shape[0]
    == len(reloaded.movies)
)

assert (
    reloaded.contextual_matrix.shape[0]
    == len(reloaded.movies)
)

print("\nSUCCESS")
print(
    result.movie["title"],
    "survived reload at catalog_index",
    saved_index,
)