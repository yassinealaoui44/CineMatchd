from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix, vstack

from src.features.metadata import (
    build_context_feature_weights,
    build_metadata_soup,
)


class NoKnownMetadataFeatures(ValueError):
    """A resolved movie cannot be represented in the fixed feature space."""


def raise_no_known_metadata_features():
    """Raise the canonical rejection from this module for safe diagnostics."""
    raise NoKnownMetadataFeatures(
        "New movie contains no metadata features known by the current TF-IDF vocabulary."
    )


@dataclass
class ExpansionResult:
    """
    Result of adding one movie to the CineMatchd catalog.
    """

    movies: pd.DataFrame
    metadata_matrix: csr_matrix
    contextual_matrix: csr_matrix

    catalog_index: int
    movie: dict


@dataclass
class BatchExpansionResult:
    """Result of one aligned append for a deterministic batch of movies."""

    movies: pd.DataFrame
    metadata_matrix: csr_matrix
    contextual_matrix: csr_matrix
    catalog_indices: list[int]
    added_movies: list[dict]
    unrepresented_movies: list[dict]


def validate_catalog_alignment(
    movies,
    metadata_matrix,
    contextual_matrix,
    feature_names=None,
):
    """
    Verify that CineMatchd's catalog and recommendation
    matrices are still perfectly aligned.
    """

    movie_count = len(movies)

    if metadata_matrix.shape[0] != movie_count:
        raise ValueError(
            "Catalog/metadata matrix alignment broken: "
            f"{movie_count} movies but "
            f"{metadata_matrix.shape[0]} metadata rows."
        )

    if contextual_matrix.shape[0] != movie_count:
        raise ValueError(
            "Catalog/contextual matrix alignment broken: "
            f"{movie_count} movies but "
            f"{contextual_matrix.shape[0]} contextual rows."
        )

    if (
        metadata_matrix.shape[1]
        != contextual_matrix.shape[1]
    ):
        raise ValueError(
            "Metadata and contextual matrices have "
            "different feature dimensions."
        )

    if feature_names is not None:
        feature_count = len(feature_names)

        if metadata_matrix.shape[1] != feature_count:
            raise ValueError(
                "Feature-name array does not match "
                "matrix width."
            )

    # catalog_index should represent the actual
    # matrix/DataFrame row position.
    if "catalog_index" in movies.columns:
        expected = np.arange(movie_count)

        actual = (
            movies["catalog_index"]
            .to_numpy()
        )

        if not np.array_equal(
            actual,
            expected,
        ):
            raise ValueError(
                "catalog_index no longer matches "
                "catalog row positions."
            )

    return True


def _prepare_catalog(movies):
    """
    Make sure the catalog has an explicit catalog_index.

    If older artifacts do not contain the column yet,
    the current row order becomes the authoritative
    catalog_index because the matrices are already
    aligned to that row order.
    """

    movies = (
        movies
        .copy()
        .reset_index(drop=True)
    )

    if "catalog_index" not in movies.columns:
        movies["catalog_index"] = np.arange(
            len(movies)
        )

    return movies


def append_movie_to_catalog(
    movies,
    metadata_matrix,
    contextual_matrix,
    vectorizer,
    feature_names,
    movie,
):
    """
    Add one fully resolved TMDB movie to CineMatchd.

    Steps:
        1. validate current artifacts
        2. check for duplicates
        3. build metadata soup
        4. transform with existing TF-IDF vectorizer
        5. build contextual vector
        6. assign stable catalog_index
        7. append catalog + both matrices
        8. validate everything again
    """

    result = append_movies_to_catalog(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        vectorizer=vectorizer,
        feature_names=feature_names,
        new_movies=[movie],
    )
    if result.unrepresented_movies:
        raise NoKnownMetadataFeatures(
            "New movie contains no metadata features "
            "known by the current TF-IDF vocabulary."
        )
    return ExpansionResult(
        movies=result.movies,
        metadata_matrix=result.metadata_matrix,
        contextual_matrix=result.contextual_matrix,
        catalog_index=result.catalog_indices[0],
        movie=result.added_movies[0],
    )


def append_movies_to_catalog(
    movies,
    metadata_matrix,
    contextual_matrix,
    vectorizer,
    feature_names,
    new_movies,
    performance=None,
):
    """Append a movie batch with one transform, concat, and vstack per matrix.

    The input order is authoritative. Movies which transform to an all-zero row
    are returned in ``unrepresented_movies`` and are not assigned an index.
    """
    movies = _prepare_catalog(movies)
    metadata_matrix = metadata_matrix.tocsr()
    contextual_matrix = contextual_matrix.tocsr()
    validate_catalog_alignment(
        movies, metadata_matrix, contextual_matrix, feature_names,
    )

    batch = [dict(movie) for movie in new_movies]
    if not batch:
        return BatchExpansionResult(
            movies, metadata_matrix, contextual_matrix, [], [], [],
        )

    existing_ids = set()
    if "tmdb_id" in movies.columns:
        existing_ids = {
            int(value)
            for value in pd.to_numeric(movies["tmdb_id"], errors="coerce").dropna()
        }
    batch_ids = set()
    for movie in batch:
        tmdb_id = movie.get("tmdb_id")
        if tmdb_id is None:
            raise ValueError("Cannot add a movie without tmdb_id.")
        tmdb_id = int(tmdb_id)
        if tmdb_id in existing_ids or tmdb_id in batch_ids:
            raise ValueError(
                f"TMDB movie {tmdb_id} already exists in the CineMatchd catalog."
            )
        batch_ids.add(tmdb_id)

    if performance is None:
        soups = [build_metadata_soup(movie) for movie in batch]
        vectors = vectorizer.transform(soups).tocsr()
    else:
        with performance.stage("feature_generation"):
            soups = [build_metadata_soup(movie) for movie in batch]
        with performance.stage("metadata_vectorization"):
            vectors = vectorizer.transform(soups).tocsr()

    if vectors.shape[1] != len(feature_names):
        raise ValueError(
            "Loaded TF-IDF vectorizer does not match the CineMatchd feature space."
        )

    represented_positions = [
        index
        for index in range(vectors.shape[0])
        if vectors.indptr[index] != vectors.indptr[index + 1]
    ]
    represented_set = set(represented_positions)
    unrepresented = [
        movie for index, movie in enumerate(batch) if index not in represented_set
    ]
    if not represented_positions:
        return BatchExpansionResult(
            movies, metadata_matrix, contextual_matrix, [], [], unrepresented,
        )

    represented_vectors = vectors[represented_positions].tocsr()
    weights = build_context_feature_weights(feature_names)
    if performance is None:
        represented_contextual = represented_vectors.multiply(weights).tocsr()
    else:
        with performance.stage("contextual_vectorization"):
            represented_contextual = represented_vectors.multiply(weights).tocsr()

    start = len(movies)
    added_movies = []
    for offset, position in enumerate(represented_positions):
        movie = batch[position]
        movie["catalog_index"] = start + offset
        movie["metadata_soup"] = soups[position]
        movie.setdefault("catalog_source", "tmdb_dynamic")
        added_movies.append(movie)

    updated_movies = pd.concat(
        [movies, pd.DataFrame(added_movies)], ignore_index=True, sort=False,
    )
    if performance is None:
        updated_metadata = vstack(
            [metadata_matrix, represented_vectors], format="csr",
        )
        updated_contextual = vstack(
            [contextual_matrix, represented_contextual], format="csr",
        )
    else:
        with performance.stage("sparse_matrix_append"):
            updated_metadata = vstack(
                [metadata_matrix, represented_vectors], format="csr",
            )
            updated_contextual = vstack(
                [contextual_matrix, represented_contextual], format="csr",
            )
        performance.increment("metadata_vstack_calls")
        performance.increment("contextual_vstack_calls")

    validate_catalog_alignment(
        updated_movies, updated_metadata, updated_contextual, feature_names,
    )
    return BatchExpansionResult(
        movies=updated_movies,
        metadata_matrix=updated_metadata,
        contextual_matrix=updated_contextual,
        catalog_indices=[movie["catalog_index"] for movie in added_movies],
        added_movies=added_movies,
        unrepresented_movies=unrepresented,
    )


def expand_movie_from_tmdb(
    tmdb_client,
    movies,
    metadata_matrix,
    contextual_matrix,
    vectorizer,
    feature_names,
    title,
    year=None,
):
    """
    Complete dynamic expansion flow:

    Letterboxd unmatched movie
              ↓
         TMDB resolution
              ↓
        metadata fetching
              ↓
          vectorization
              ↓
        catalog expansion
    """

    movie = tmdb_client.resolve_and_fetch(
        title=title,
        year=year,
    )

    if movie is None:
        return None

    return append_movie_to_catalog(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        vectorizer=vectorizer,
        feature_names=feature_names,
        movie=movie,
    )
