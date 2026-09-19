import pandas as pd
import pytest
from sklearn.feature_extraction.text import TfidfVectorizer

from src.artifacts.loader import RecommenderArtifacts


@pytest.fixture
def small_artifacts():
    vectorizer = TfidfVectorizer(tokenizer=str.split, token_pattern=None, lowercase=False)
    matrix = vectorizer.fit_transform([
        "genre_drama keyword_family" if i % 2 else "genre_crime keyword_mafia"
        for i in range(14)
    ]).tocsr()
    movies = pd.DataFrame([
        {"catalog_index": i, "tmdb_id": 100 + i, "title": f"Film {i}",
         "year": 2000 + i, "genres": ["Drama"], "keywords": ["Family"],
         "directors": ["Director"], "cast": [], "poster_path": f"/film{i}.jpg"}
        for i in range(14)
    ])
    return RecommenderArtifacts(movies, matrix, matrix.copy(), vectorizer,
                                vectorizer.get_feature_names_out(), "test")
