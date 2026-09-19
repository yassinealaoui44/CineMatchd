from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

import pandas as pd
from scipy.sparse import load_npz, save_npz

from src.catalog.expansion import (
    validate_catalog_alignment,
)


DEFAULT_SNAPSHOT_ROOT = Path(
    "data/processed/catalog_snapshots"
)


@dataclass
class CatalogSnapshot:
    movies: pd.DataFrame
    metadata_matrix: object
    contextual_matrix: object
    snapshot_id: str


def _create_snapshot_id():
    timestamp = datetime.now(
        timezone.utc
    ).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    random_part = uuid4().hex[:8]

    return f"{timestamp}_{random_part}"


def _atomic_write_text(
    path,
    text,
):
    """
    Atomically replace a small text file.

    Used for the CURRENT snapshot pointer.
    """

    path = Path(path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temporary_path = path.with_name(
        f".{path.name}.{uuid4().hex}.tmp"
    )

    with open(
        temporary_path,
        "w",
        encoding="utf-8",
    ) as file:
        file.write(text)

        file.flush()

        os.fsync(
            file.fileno()
        )

    os.replace(
        temporary_path,
        path,
    )


def save_catalog_snapshot(
    movies,
    metadata_matrix,
    contextual_matrix,
    feature_names=None,
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
):
    """
    Save one complete CineMatchd catalog state.

    The CURRENT pointer is changed only after the
    complete snapshot has been written and validated.
    """

    snapshot_root = Path(
        snapshot_root
    )

    snapshot_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    validate_catalog_alignment(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        feature_names=feature_names,
    )

    snapshot_id = (
        _create_snapshot_id()
    )

    temporary_directory = (
        snapshot_root
        / f".{snapshot_id}.tmp"
    )

    final_directory = (
        snapshot_root
        / snapshot_id
    )

    temporary_directory.mkdir()

    try:
        movies_path = (
            temporary_directory
            / "movies.pkl"
        )

        metadata_path = (
            temporary_directory
            / "metadata_matrix.npz"
        )

        contextual_path = (
            temporary_directory
            / "contextual_matrix.npz"
        )

        manifest_path = (
            temporary_directory
            / "manifest.json"
        )

        movies.to_pickle(
            movies_path
        )

        save_npz(
            metadata_path,
            metadata_matrix,
        )

        save_npz(
            contextual_path,
            contextual_matrix,
        )

        manifest = {
            "snapshot_id": snapshot_id,
            "movie_count": len(movies),
            "feature_count":
                metadata_matrix.shape[1],
            "created_at":
                datetime.now(
                    timezone.utc
                ).isoformat(),
        }

        with open(
            manifest_path,
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                manifest,
                file,
                indent=2,
            )

        # Reload what we just saved.
        # This verifies the actual files on disk,
        # not merely the objects still in memory.

        saved_movies = pd.read_pickle(
            movies_path
        )

        saved_metadata = load_npz(
            metadata_path
        ).tocsr()

        saved_contextual = load_npz(
            contextual_path
        ).tocsr()

        validate_catalog_alignment(
            movies=saved_movies,
            metadata_matrix=saved_metadata,
            contextual_matrix=saved_contextual,
            feature_names=feature_names,
        )

        # Rename the whole completed directory.
        os.replace(
            temporary_directory,
            final_directory,
        )

        # Only NOW make this snapshot active.
        _atomic_write_text(
            snapshot_root / "CURRENT",
            snapshot_id,
        )

        return snapshot_id

    except Exception:
        if temporary_directory.exists():
            shutil.rmtree(
                temporary_directory,
                ignore_errors=True,
            )

        raise


def get_current_snapshot_id(
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
):
    snapshot_root = Path(
        snapshot_root
    )

    current_path = (
        snapshot_root / "CURRENT"
    )

    if not current_path.exists():
        return None

    snapshot_id = (
        current_path
        .read_text(
            encoding="utf-8"
        )
        .strip()
    )

    if snapshot_id:
        from src.artifacts.storage import validate_snapshot_id
        validate_snapshot_id(snapshot_id)
    return snapshot_id or None


def load_current_catalog_snapshot(
    snapshot_root=DEFAULT_SNAPSHOT_ROOT,
    feature_names=None,
):
    """
    Load the catalog snapshot currently marked active.
    """

    snapshot_root = Path(
        snapshot_root
    )

    snapshot_id = (
        get_current_snapshot_id(
            snapshot_root
        )
    )

    if snapshot_id is None:
        raise FileNotFoundError(
            "No active CineMatchd catalog "
            "snapshot exists."
        )

    snapshot_directory = (
        snapshot_root
        / snapshot_id
    )

    if not snapshot_directory.exists():
        raise FileNotFoundError(
            "CURRENT points to a catalog "
            "snapshot that does not exist."
        )

    movies = pd.read_pickle(
        snapshot_directory
        / "movies.pkl"
    )

    metadata_matrix = load_npz(
        snapshot_directory
        / "metadata_matrix.npz"
    ).tocsr()

    contextual_matrix = load_npz(
        snapshot_directory
        / "contextual_matrix.npz"
    ).tocsr()

    validate_catalog_alignment(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        feature_names=feature_names,
    )

    manifest = json.loads((snapshot_directory / "manifest.json").read_text(encoding="utf-8"))
    if (manifest.get("snapshot_id") != snapshot_id or
            manifest.get("movie_count") != len(movies) or
            manifest.get("feature_count") != metadata_matrix.shape[1]):
        raise ValueError("Snapshot manifest does not match catalog dimensions or ID.")

    return CatalogSnapshot(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix,
        snapshot_id=snapshot_id,
    )
