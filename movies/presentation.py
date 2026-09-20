import re
from urllib.parse import urlsplit


TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
TMDB_POSTER_SIZES = frozenset({"w92", "w154", "w185", "w342", "w500"})
POSTER_FILENAME = re.compile(r"[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", re.IGNORECASE)


def normalized_poster_path(poster_path):
    """Accept TMDB image paths and legacy HTTP(S) image URLs, never sentinel text."""
    if not isinstance(poster_path, str):
        return ""
    value = poster_path.strip()
    if not value or any(character.isspace() or ord(character) < 32 for character in value):
        return ""

    # Some legacy rows contain the full image URL instead of TMDB's file path.
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"}:
            if (parsed.hostname and parsed.port != 0 and not parsed.username
                    and not parsed.password and not parsed.fragment
                    and POSTER_FILENAME.fullmatch(parsed.path.rsplit("/", 1)[-1])):
                return parsed.geturl()
            return ""
    except ValueError:
        return ""

    filename = value.lstrip("/")
    return f"/{filename}" if POSTER_FILENAME.fullmatch(filename) else ""


def movie_poster_url(poster_path, *, size="w185"):
    """Return a display-ready poster URL without making a TMDB API request."""
    value = normalized_poster_path(poster_path)
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value

    if size not in TMDB_POSTER_SIZES:
        raise ValueError(f"Unsupported TMDB poster size: {size}")

    return f"{TMDB_IMAGE_BASE_URL}/{size}{value}"
