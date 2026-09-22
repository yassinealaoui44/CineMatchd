from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix, vstack

from src.features.metadata import vectorize_movie


class NoKnownMetadataFeatures(ValueError):
    """A resolved movie cannot be represented in the fixed feature space."""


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


def _movie_already_exists(
    movies,
    tmdb_id,
):
    """
    Check whether this TMDB movie already exists
    in the shared CineMatchd catalog.
    """

    if (
        tmdb_id is None
        or "tmdb_id" not in movies.columns
    ):
        return False

    existing_ids = pd.to_numeric(
        movies["tmdb_id"],
        errors="coerce",
    )

    return bool(
        existing_ids.eq(
            int(tmdb_id)
        ).any()
    )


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

    movies = _prepare_catalog(movies)

    metadata_matrix = (
        metadata_matrix.tocsr()
    )

    contextual_matrix = (
        contextual_matrix.tocsr()
    )

    validate_catalog_alignment(
        movies,
        metadata_matrix,
        contextual_matrix,
        feature_names,
    )

    tmdb_id = movie.get("tmdb_id")

    if tmdb_id is None:
        raise ValueError(
            "Cannot add a movie without tmdb_id."
        )

    if _movie_already_exists(
        movies,
        tmdb_id,
    ):
        raise ValueError(
            f"TMDB movie {tmdb_id} already exists "
            "in the CineMatchd catalog."
        )

    (
        metadata_soup,
        metadata_vector,
        contextual_vector,
    ) = vectorize_movie(
        movie=movie,
        vectorizer=vectorizer,
        feature_names=feature_names,
    )

    if metadata_vector.nnz == 0:
        raise NoKnownMetadataFeatures(
            "New movie contains no metadata features "
            "known by the current TF-IDF vocabulary."
        )

    new_catalog_index = len(movies)

    new_movie = dict(movie)

    new_movie["catalog_index"] = (
        new_catalog_index
    )

    new_movie["metadata_soup"] = (
        metadata_soup
    )

    new_movie.setdefault(
        "catalog_source",
        "tmdb_dynamic",
    )

    new_movie_df = pd.DataFrame(
        [new_movie]
    )

    updated_movies = pd.concat(
        [
            movies,
            new_movie_df,
        ],
        ignore_index=True,
        sort=False,
    )

    updated_metadata_matrix = vstack(
        [
            metadata_matrix,
            metadata_vector,
        ],
        format="csr",
    )

    updated_contextual_matrix = vstack(
        [
            contextual_matrix,
            contextual_vector,
        ],
        format="csr",
    )

    validate_catalog_alignment(
        updated_movies,
        updated_metadata_matrix,
        updated_contextual_matrix,
        feature_names,
    )

    return ExpansionResult(
        movies=updated_movies,
        metadata_matrix=updated_metadata_matrix,
        contextual_matrix=updated_contextual_matrix,
        catalog_index=new_catalog_index,
        movie=new_movie,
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
