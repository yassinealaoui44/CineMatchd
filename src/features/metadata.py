import numpy as np 
from scipy.sparse import csr_matrix 

def normalize_feature_token(value):
    return(
        str(value).lower().strip().replace(" ","_")
    )
def safe_list(value):
    if isinstance(value,list):
        return value
    return []
def build_metadata_soup(movie):
    tokens = []

    for genre in safe_list(movie.get("genres")):
        tokens.append(
            "genre_" + normalize_feature_token(genre)
        )

    for keyword in safe_list(movie.get("keywords")):
        tokens.append(
            "keyword_" + normalize_feature_token(keyword)
        )

    for director in safe_list(movie.get("directors")):
        tokens.append(
            "director_" + normalize_feature_token(director)
        )

    # CineMatchd uses at most the first 10 actors.
    for actor in safe_list(movie.get("cast"))[:10]:
        tokens.append(
            "actor_" + normalize_feature_token(actor)
        )

    return " ".join(tokens)

def build_context_feature_weights(feature_names):
    feature_names = np.asarray(feature_names)

    weights = np.ones(
        len(feature_names),
        dtype=float,
    )

    for index, feature in enumerate(feature_names):

        if feature.startswith("genre_"):
            weights[index] = 1.0

        elif feature.startswith("keyword_"):
            weights[index] = 1.0

        elif feature.startswith("director_"):
            weights[index] = np.sqrt(0.8)

        elif feature.startswith("actor_"):
            weights[index] = np.sqrt(0.4)

    return weights
def build_contextual_vector(
    metadata_vector,
    feature_names):
    if metadata_vector.shape[0] != 1:
        raise ValueError(
            "metadata_vector must contain exactly one movie."
        )

    if metadata_vector.shape[1] != len(feature_names):
        raise ValueError(
            "metadata vector width does not match "
            "the feature-name array."
        )

    weights = build_context_feature_weights(
        feature_names
    )

    contextual_vector = metadata_vector.multiply(
        weights
    )

    return contextual_vector.tocsr()
def vectorize_movie(
    movie,
    vectorizer,
    feature_names
):
    metadata_soup = build_metadata_soup(movie)

    metadata_vector = vectorizer.transform(
        [metadata_soup]
    ).tocsr()

    if metadata_vector.shape[1] != len(feature_names):
        raise ValueError(
            "Loaded TF-IDF vectorizer does not match "
            "the CineMatchd feature space."
        )

    contextual_vector = build_contextual_vector(
        metadata_vector,
        feature_names,
    )

    return (
        metadata_soup,
        metadata_vector,
        contextual_vector,
    )