"""Keep exception values (HTTP URLs, SQL parameters, uploaded data) out of logs."""
import logging


class SafeFormatter(logging.Formatter):
    def formatException(self, exc_info):
        return f"Exception type: {exc_info[0].__name__}"
