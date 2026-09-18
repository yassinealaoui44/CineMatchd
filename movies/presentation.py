from urllib.parse import urlparse


TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
TMDB_POSTER_SIZES = frozenset({"w92", "w154", "w185", "w342", "w500"})


def movie_poster_url(poster_path, *, size="w185"):
    """Return a display-ready poster URL without making a TMDB API request."""
    if not poster_path:
        return ""

    value = str(poster_path).strip()
    if not value:
        return ""

    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return value

    if size not in TMDB_POSTER_SIZES:
        raise ValueError(f"Unsupported TMDB poster size: {size}")

    return f"{TMDB_IMAGE_BASE_URL}/{size}/{value.lstrip('/')}"
