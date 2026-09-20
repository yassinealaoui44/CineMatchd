"""Keep exception values (HTTP URLs, SQL parameters, uploaded data) out of logs."""
import logging
from pathlib import Path
import traceback


class SafeFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # Keep call sites and exception types, never values, source lines or locals.
        # A pandas/HTTP/SQL exception may embed private history or credentials.
        lines = []
        error = exc_info[1]
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            lines.append(f"Exception type: {type(error).__name__}")
            for frame in traceback.extract_tb(error.__traceback__):
                lines.append(f"  {Path(frame.filename).name}:{frame.lineno} in {frame.name}")
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        return "\n".join(lines)
