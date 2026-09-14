from src.engine.profile import build_user_preference_vector
from src.engine.recommender import recommend_for_user
from src.engine.contextual import recommend_more_like_this
from pathlib import Path
import pandas as pd 



from pathlib import Path

import pandas as pd
from scipy.sparse import load_npz


PROJECT_ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = (
    PROJECT_ROOT
    / "data"
    / "processed"
)

movies = pd.read_pickle(
    DATA_DIR
    / "movies_expanded_features.pkl"
)

metadata_matrix = load_npz(
    DATA_DIR
    / "metadata_matrix_expanded.npz"
)

print(
    "Movies:",
    movies.shape
)

print(
    "Metadata matrix:",
    metadata_matrix.shape
)
user_profile = build_user_preference_vector(movies,metadata_matrix)
print(user_profile.shape)
def test_recommend_for_user():

    user_profile = (
        build_user_preference_vector(
            movies,
            metadata_matrix
        )
    )

    print(
        "\nUser profile shape:",
        user_profile.shape
    )

    recommendations = recommend_for_user(
        movies,
        metadata_matrix,
        user_profile,
        n=10
    )

    print(
        "\nRecommendations:"
    )

    print(
        recommendations
    )

    assert user_profile.shape == (
        1,
        metadata_matrix.shape[1]
    )

    assert len(recommendations) == 10
    
def test_recommend_more_like_this():
    seed_movie = "Cruella"
    user_profile = (
            build_user_preference_vector(
                movies,
                metadata_matrix
            )
        )
    more_like_this = recommend_more_like_this(seed_movie,movies,metadata_matrix,user_profile)
    print("more like ", seed_movie)
    print(more_like_this)
    assert user_profile.shape == (
            1,
            metadata_matrix.shape[1]
        )
    
    assert len(more_like_this) == 10