"""Basic application logging setup."""

import logging

from app.core.config import get_settings


def configure_logging() -> None:
    """Configure root logger based on application settings."""
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )