"""Small, idempotent logging configuration for the application."""

import logging
import sys
import time


class UTCFormatter(logging.Formatter):
    """Format standard-library log timestamps in UTC."""

    converter = time.gmtime


def configure_logging(level: str) -> None:
    """Set a consistent root logger without adding duplicate handlers."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    if not root_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            UTCFormatter(
                fmt="%(asctime)sZ %(levelname)s %(name)s %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )
        root_logger.addHandler(handler)
    else:
        for handler in root_logger.handlers:
            if handler.formatter is None:
                handler.setFormatter(
                    UTCFormatter(
                        fmt="%(asctime)sZ %(levelname)s %(name)s %(message)s",
                        datefmt="%Y-%m-%dT%H:%M:%S",
                    )
                )
