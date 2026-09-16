from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import load_npz

from src.artifacts.store import (
    DEFAULT_SNAPSHOT_ROOT,
    get_current_snapshot_id,
    load_current_catalog_snapshot,
)
from src.catalog.expansion import (
    validate_catalog_alignment,
)


DEFAULT_MOVIES_PATH = Path(
    "data/processed/movies_expanded_features.pkl"
)

DEFAULT_METADATA_MATRIX_PATH = Path(
    "data/processed/metadata_matrix_expanded.npz"
)

DEFAULT_CONTEXTUAL_MATRIX_PATH = Path(
    "data/processed/context_metadata_matrix_expanded.npz"
)

DEFAULT_FEATURE_NAMES_PATH = Path(
    "data/processed/metadata_feature_names_expanded.npy"
)

DEFAULT_VECTORIZER_PATH = Path(
    "data/processed/metadata_vectorizer_expanded.joblib"
)


@dataclass
class RecommenderArtifacts:
    movies: pd.DataFrame
    metadata_matrix: object
    contextual_matrix: object

    vectorizer: object
    feature_names: np.ndarray

    source: str
    snapshot_id: str | None = None


def _ensure_catalog_index(movies):
    """
    Older CineMatchd artifacts may not yet contain
    catalog_index explicitly.

    Since their DataFrame row order is already aligned
    with the recommendation matrices, that row position
    becomes catalog_index.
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


def _load_legacy_catalog(
    movies_path,
    metadata_matrix_path,
    contextual_matrix_path,
    feature_names,
):
    """
    Load CineMatchd's original expanded artifacts.

    Used when no dynamic catalog snapshot exists yet.
    """

    movies = pd.read_pickle(
        movies_path
    )

    movies = _ensure_catalog_index(
        movies
    )

    metadata_matrix = load_npz(
        metadata_matrix_path
    ).tocsr()

    contextual_matrix = load_npz(
        contextual_matrix_path
    ).tocsr()

    validate_catalog_alignment(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        feature_names=feature_names,
    )

    return (
        movies,
        metadata_matrix,
        contextual_matrix,
    )


def load_recommender_artifacts(
    movies_path=DEFAULT_MOVIES_PATH,
    metadata_matrix_path=DEFAULT_METADATA_MATRIX_PATH,
    contextual_matrix_path=DEFAULT_CONTEXTUAL_MATRIX_PATH,
    feature_names_path=DEFAULT_FEATURE_NAMES_PATH,
    vectorizer_path=DEFAULT_VECTORIZER_PATH,
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
):
    """
    Load the complete CineMatchd recommendation state.

    Priority:
        1. active dynamic snapshot
        2. original 5652-movie artifacts

    The TF-IDF vectorizer and feature-name array remain
    shared because dynamic expansion does not refit the
    vocabulary.
    """

    movies_path = Path(
        movies_path
    )

    metadata_matrix_path = Path(
        metadata_matrix_path
    )

    contextual_matrix_path = Path(
        contextual_matrix_path
    )

    feature_names_path = Path(
        feature_names_path
    )

    vectorizer_path = Path(
        vectorizer_path
    )

    snapshot_root = Path(
        snapshot_root
    )

    vectorizer = joblib.load(
        vectorizer_path
    )

    feature_names = np.load(
        feature_names_path,
        allow_pickle=True,
    )

    # Extra protection:
    # vectorizer and feature-name array must describe
    # exactly the same feature space.
    if hasattr(
        vectorizer,
        "get_feature_names_out",
    ):
        vectorizer_feature_count = len(
            vectorizer.get_feature_names_out()
        )

        if (
            vectorizer_feature_count
            != len(feature_names)
        ):
            raise ValueError(
                "TF-IDF vectorizer and feature-name "
                "array have different dimensions."
            )

    snapshot_id = (
        get_current_snapshot_id(
            snapshot_root
        )
    )

    if snapshot_id is not None:

        snapshot = (
            load_current_catalog_snapshot(
                snapshot_root=snapshot_root,
                feature_names=feature_names,
            )
        )

        movies = snapshot.movies
        metadata_matrix = (
            snapshot.metadata_matrix
        )
        contextual_matrix = (
            snapshot.contextual_matrix
        )

        source = "snapshot"

    else:

        (
            movies,
            metadata_matrix,
            contextual_matrix,
        ) = _load_legacy_catalog(
            movies_path=movies_path,
            metadata_matrix_path=
                metadata_matrix_path,
            contextual_matrix_path=
                contextual_matrix_path,
            feature_names=feature_names,
        )

        source = "legacy"

    validate_catalog_alignment(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        feature_names=feature_names,
    )

    return RecommenderArtifacts(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        vectorizer=vectorizer,
        feature_names=feature_names,
        source=source,
        snapshot_id=snapshot_id,
    )