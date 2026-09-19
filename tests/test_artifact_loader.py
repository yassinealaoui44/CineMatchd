import joblib
import numpy as np
import pandas as pd

from scipy.sparse import (
    save_npz,
    vstack,
)
from sklearn.feature_extraction.text import (
    TfidfVectorizer,
)

from src.artifacts.loader import (
    load_recommender_artifacts,
)
from src.artifacts.store import (
    save_catalog_snapshot,
)


def build_artifacts(tmp_path):
    soups = [
        "genre_crime keyword_mafia",
        "genre_drama keyword_family",
    ]

    vectorizer = TfidfVectorizer(
        tokenizer=str.split,
        preprocessor=None,
        token_pattern=None,
        lowercase=False,
    )

    metadata_matrix = (
        vectorizer
        .fit_transform(soups)
        .tocsr()
    )

    contextual_matrix = (
        metadata_matrix.copy()
    )

    feature_names = (
        vectorizer
        .get_feature_names_out()
    )

    movies = pd.DataFrame(
        [
            {
                "tmdb_id": 10,
                "title": "Movie A",
            },
            {
                "tmdb_id": 20,
                "title": "Movie B",
            },
        ]
    )

    movies_path = (
        tmp_path / "movies.pkl"
    )

    metadata_path = (
        tmp_path / "metadata.npz"
    )

    contextual_path = (
        tmp_path / "contextual.npz"
    )

    feature_names_path = (
        tmp_path / "features.npy"
    )

    vectorizer_path = (
        tmp_path / "vectorizer.joblib"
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

    np.save(
        feature_names_path,
        feature_names,
    )

    joblib.dump(
        vectorizer,
        vectorizer_path,
    )

    return {
        "movies": movies,
        "metadata_matrix": metadata_matrix,
        "contextual_matrix":
            contextual_matrix,
        "feature_names":
            feature_names,
        "vectorizer":
            vectorizer,

        "movies_path": movies_path,
        "metadata_path": metadata_path,
        "contextual_path":
            contextual_path,
        "feature_names_path":
            feature_names_path,
        "vectorizer_path":
            vectorizer_path,
    }


def test_local_loader_reuses_objects_until_current_changes(tmp_path):
    data = build_artifacts(tmp_path)
    root = tmp_path / "snapshots"
    kwargs = dict(
        movies_path=data["movies_path"], metadata_matrix_path=data["metadata_path"],
        contextual_matrix_path=data["contextual_path"], feature_names_path=data["feature_names_path"],
        vectorizer_path=data["vectorizer_path"], snapshot_root=root,
    )
    before = load_recommender_artifacts(**kwargs)
    assert load_recommender_artifacts(**kwargs) is before
    snapshot_id = save_catalog_snapshot(
        before.movies, before.metadata_matrix, before.contextual_matrix,
        before.feature_names, snapshot_root=root,
    )
    after = load_recommender_artifacts(**kwargs)
    assert after is not before
    assert after.snapshot_id == snapshot_id
    assert load_recommender_artifacts(**kwargs) is after


def test_loader_uses_legacy_without_snapshot(
    tmp_path,
):
    data = build_artifacts(
        tmp_path
    )

    snapshot_root = (
        tmp_path / "snapshots"
    )

    artifacts = (
        load_recommender_artifacts(
            movies_path=
                data["movies_path"],
            metadata_matrix_path=
                data["metadata_path"],
            contextual_matrix_path=
                data["contextual_path"],
            feature_names_path=
                data["feature_names_path"],
            vectorizer_path=
                data["vectorizer_path"],
            snapshot_root=
                snapshot_root,
        )
    )

    assert artifacts.source == "legacy"

    assert artifacts.snapshot_id is None

    assert len(
        artifacts.movies
    ) == 2

    assert list(
        artifacts.movies[
            "catalog_index"
        ]
    ) == [0, 1]


def test_loader_prefers_snapshot(
    tmp_path,
):
    data = build_artifacts(
        tmp_path
    )

    snapshot_root = (
        tmp_path / "snapshots"
    )

    movies = data[
        "movies"
    ].copy()

    movies["catalog_index"] = [
        0,
        1,
    ]

    new_movie = pd.DataFrame(
        [
            {
                "catalog_index": 2,
                "tmdb_id": 30,
                "title": "Movie C",
            }
        ]
    )

    movies = pd.concat(
        [
            movies,
            new_movie,
        ],
        ignore_index=True,
    )

    new_vector = (
        data["vectorizer"]
        .transform(
            ["genre_crime"]
        )
        .tocsr()
    )

    metadata_matrix = vstack(
        [
            data[
                "metadata_matrix"
            ],
            new_vector,
        ],
        format="csr",
    )

    contextual_matrix = vstack(
        [
            data[
                "contextual_matrix"
            ],
            new_vector,
        ],
        format="csr",
    )

    snapshot_id = (
        save_catalog_snapshot(
            movies=movies,
            metadata_matrix=
                metadata_matrix,
            contextual_matrix=
                contextual_matrix,
            feature_names=
                data[
                    "feature_names"
                ],
            snapshot_root=
                snapshot_root,
        )
    )

    artifacts = (
        load_recommender_artifacts(
            movies_path=
                data["movies_path"],
            metadata_matrix_path=
                data["metadata_path"],
            contextual_matrix_path=
                data[
                    "contextual_path"
                ],
            feature_names_path=
                data[
                    "feature_names_path"
                ],
            vectorizer_path=
                data[
                    "vectorizer_path"
                ],
            snapshot_root=
                snapshot_root,
        )
    )

    assert artifacts.source == "snapshot"

    assert (
        artifacts.snapshot_id
        == snapshot_id
    )

    assert len(
        artifacts.movies
    ) == 3

    assert (
        artifacts.movies.iloc[
            2
        ]["tmdb_id"]
        == 30
    )
