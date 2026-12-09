"""The service's logging: one line per message, at the level set by LOG_LEVEL."""

import logging.config
import os

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


def configure_logging() -> None:
    """Sets up the service's log format and level (LOG_LEVEL, default INFO)."""
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "default": {
                    "style": "{",
                    "datefmt": "%Y-%m-%d %H:%M:%S",
                    "format": "{asctime} {levelname:<8} [{name}:{lineno}] {message}",
                },
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "default",
                    "level": LOG_LEVEL,
                },
            },
            "root": {
                "handlers": ["console"],
                "level": LOG_LEVEL,
            },
            "loggers": {
                "api": {
                    "handlers": ["console"],
                    "level": LOG_LEVEL,
                    "propagate": False,
                },
                "uvicorn": {
                    "handlers": ["console"],
                    "level": "WARNING",
                    "propagate": False,
                },
                # The request middleware in main.py logs each request once; uvicorn's own access
                # line would repeat it with the client's address and the query string.
                "uvicorn.access": {
                    "level": "WARNING",
                    "propagate": False,
                },
                "python_multipart": {
                    "level": "WARNING",
                    "propagate": False,
                },
            },
        }
    )
