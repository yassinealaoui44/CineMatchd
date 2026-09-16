import numpy as np
import pandas as pd

from scipy.sparse import csr_matrix

from src.artifacts.store import (
    get_current_snapshot_id,
    load_current_catalog_snapshot,
    save_catalog_snapshot,
)


def build_fake_artifacts():
    movies = pd.DataFrame(
        [
            {
                "catalog_index": 0,
                "tmdb_id": 10,
                "title": "Movie A",
            },
            {
                "catalog_index": 1,
                "tmdb_id": 20,
                "title": "Movie B",
            },
        ]
    )

    metadata_matrix = csr_matrix(
        np.array(
            [
                [1.0, 0.0, 0.5],
                [0.0, 1.0, 0.2],
            ]
        )
    )

    contextual_matrix = csr_matrix(
        np.array(
            [
                [1.0, 0.0, 0.3],
                [0.0, 1.0, 0.1],
            ]
        )
    )

    return (
        movies,
        metadata_matrix,
        contextual_matrix,
    )


def test_save_and_load_snapshot(
    tmp_path,
):
    (
        movies,
        metadata_matrix,
        contextual_matrix,
    ) = build_fake_artifacts()

    root = (
        tmp_path
        / "catalog_snapshots"
    )

    snapshot_id = (
        save_catalog_snapshot(
            movies=movies,
            metadata_matrix=metadata_matrix,
            contextual_matrix=contextual_matrix,
            snapshot_root=root,
        )
    )

    assert (
        get_current_snapshot_id(root)
        == snapshot_id
    )

    snapshot = (
        load_current_catalog_snapshot(
            snapshot_root=root
        )
    )

    assert snapshot.snapshot_id == snapshot_id

    assert len(snapshot.movies) == 2

    assert (
        snapshot.metadata_matrix.shape
        == (2, 3)
    )

    assert (
        snapshot.contextual_matrix.shape
        == (2, 3)
    )


def test_new_snapshot_becomes_current(
    tmp_path,
):
    (
        movies,
        metadata_matrix,
        contextual_matrix,
    ) = build_fake_artifacts()

    root = (
        tmp_path
        / "catalog_snapshots"
    )

    first = save_catalog_snapshot(
        movies,
        metadata_matrix,
        contextual_matrix,
        snapshot_root=root,
    )

    movies_second = movies.copy()

    movies_second.loc[
        len(movies_second)
    ] = {
        "catalog_index": 2,
        "tmdb_id": 30,
        "title": "Movie C",
    }

    extra_row = csr_matrix(
        [[0.5, 0.5, 0.5]]
    )

    from scipy.sparse import vstack

    metadata_second = vstack(
        [
            metadata_matrix,
            extra_row,
        ],
        format="csr",
    )

    contextual_second = vstack(
        [
            contextual_matrix,
            extra_row,
        ],
        format="csr",
    )

    second = save_catalog_snapshot(
        movies_second,
        metadata_second,
        contextual_second,
        snapshot_root=root,
    )

    assert first != second

    assert (
        get_current_snapshot_id(root)
        == second
    )

    snapshot = (
        load_current_catalog_snapshot(
            root
        )
    )

    assert len(snapshot.movies) == 3