from dataclasses import dataclass
from pathlib import Path
from threading import RLock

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


def validate_runtime_artifacts(artifacts):
    validate_catalog_alignment(artifacts.movies, artifacts.metadata_matrix,
                               artifacts.contextual_matrix, artifacts.feature_names)
    if "catalog_index" not in artifacts.movies:
        raise ValueError("Runtime catalog requires an explicit catalog_index.")
    if "tmdb_id" in artifacts.movies:
        ids = pd.to_numeric(artifacts.movies["tmdb_id"], errors="coerce").dropna()
        if ids.duplicated().any():
            raise ValueError("Runtime catalog contains duplicate TMDB IDs.")
    for matrix in (artifacts.metadata_matrix, artifacts.contextual_matrix):
        if not np.isfinite(matrix.data).all():
            raise ValueError("Runtime matrix contains non-finite values.")
    if not np.array_equal(artifacts.vectorizer.get_feature_names_out(), artifacts.feature_names):
        raise ValueError("Vectorizer vocabulary differs from feature-name order.")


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


def _load_local_artifacts(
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
        if not np.array_equal(vectorizer.get_feature_names_out(), feature_names):
            raise ValueError(
                "TF-IDF vectorizer and feature-name "
                "array have different feature order or dimensions."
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

    artifacts = RecommenderArtifacts(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        vectorizer=vectorizer,
        feature_names=feature_names,
        source=source,
        snapshot_id=snapshot_id,
    )
    validate_runtime_artifacts(artifacts)
    return artifacts


_cache_lock = RLock()
_cached_key = None
_cached_artifacts = None


def load_recommender_artifacts(
    movies_path=DEFAULT_MOVIES_PATH,
    metadata_matrix_path=DEFAULT_METADATA_MATRIX_PATH,
    contextual_matrix_path=DEFAULT_CONTEXTUAL_MATRIX_PATH,
    feature_names_path=DEFAULT_FEATURE_NAMES_PATH,
    vectorizer_path=DEFAULT_VECTORIZER_PATH,
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
    *, storage_backend=None,
):
    """Cache one read-only artifact set; observe CURRENT on each access."""
    from src.artifacts.storage import backend_name, get_r2_store

    if (storage_backend or backend_name()) == "r2":
        return get_r2_store().load()
    paths = [Path(p) for p in (movies_path, metadata_matrix_path,
             contextual_matrix_path, feature_names_path, vectorizer_path)]
    snapshot_id = get_current_snapshot_id(snapshot_root)
    active_paths = paths[3:] if snapshot_id else paths
    if snapshot_id:
        active_paths += [Path(snapshot_root) / snapshot_id / name for name in
                         ("movies.pkl", "metadata_matrix.npz", "contextual_matrix.npz", "manifest.json")]
    key = (str(Path(snapshot_root).resolve()), snapshot_id,
           tuple((str(p.resolve()), p.stat().st_mtime_ns, p.stat().st_size) for p in active_paths))
    global _cached_key, _cached_artifacts
    with _cache_lock:
        if _cached_key != key:
            _cached_artifacts = None
            _cached_key = None
            _cached_artifacts = _load_local_artifacts(
                movies_path, metadata_matrix_path, contextual_matrix_path,
                feature_names_path, vectorizer_path, snapshot_root,
            )
            _cached_key = key
        return _cached_artifacts
