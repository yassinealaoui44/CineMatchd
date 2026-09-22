"""Keep private exception values out of logs; allow known catalog diagnostics."""
import logging
from pathlib import Path
import re
import traceback


# Full matches only: these messages consist of application literals and counts.
# Unknown pandas/HTTP/SQL errors can embed credentials or entire private rows.
SAFE_CATALOG_MESSAGES = (
    r"New movie contains no metadata features known by the current TF-IDF vocabulary\.",
    r"Cannot add a movie without tmdb_id\.",
    r"TMDB movie [0-9]+ already exists in the CineMatchd catalog\.",
    r"Catalog/(?:metadata|contextual) matrix alignment broken: [0-9]+ movies but [0-9]+ (?:metadata|contextual) rows\.",
    r"Metadata and contextual matrices have different feature dimensions\.",
    r"Feature-name array does not match matrix width\.",
    r"catalog_index no longer matches catalog row positions\.",
    r"metadata_vector must contain exactly one movie\.",
    r"metadata vector width does not match the feature-name array\.",
    r"Loaded TF-IDF vectorizer does not match the CineMatchd feature space\.",
)


class SafeFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # Keep traceback call sites without source lines or locals.
        lines = []
        error = exc_info[1]
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            lines.append(f"Exception type: {type(error).__name__}")
            message = str(error) if isinstance(error, ValueError) else ""
            if any(re.fullmatch(pattern, message) for pattern in SAFE_CATALOG_MESSAGES):
                lines.append(f"Exception message: {message}")
            for frame in traceback.extract_tb(error.__traceback__):
                lines.append(f"  {Path(frame.filename).name}:{frame.lineno} in {frame.name}")
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        return "\n".join(lines)
