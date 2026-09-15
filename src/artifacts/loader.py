from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from scipy.sparse import load_npz


@dataclass
class RecommenderArtifacts:
    movies: pd.DataFrame
    metadata_matrix: object
    contextual_matrix: object


def load_recommender_artifacts():
    project_root = (
        Path(__file__)
        .resolve()
        .parents[2]
    )

    data_dir = (
        project_root
        / "data"
        / "processed"
    )

    movies = pd.read_pickle(
        data_dir
        / "movies_expanded_features.pkl"
    )

    metadata_matrix = load_npz(
        data_dir
        / "metadata_matrix_expanded.npz"
    )

    contextual_matrix = load_npz(
        data_dir
        / "context_metadata_matrix_expanded.npz"
    )

    if len(movies) != metadata_matrix.shape[0]:
        raise ValueError(
            "Movie catalog and metadata matrix are not aligned."
        )

    if len(movies) != contextual_matrix.shape[0]:
        raise ValueError(
            "Movie catalog and contextual matrix are not aligned."
        )

    if metadata_matrix.shape != contextual_matrix.shape:
        raise ValueError(
            "Global and contextual matrices have incompatible shapes."
        )

    return RecommenderArtifacts(
        movies=movies,
        metadata_matrix=metadata_matrix,
        contextual_matrix=contextual_matrix
    )