"""Configure logging for the MCP server. """

from __future__ import annotations

import logging
import sys
from pathlib import Path


def configure_logging(level: str = "INFO", log_file: str | None = None) -> None:
    """Configure root logging to stderr.
    
    Args:
        level: log level name (INFO, DEBUG, ...).
        log_file: optional path; if set, logs also go to this file.
    """
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
 
    if log_file:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)  # create logs/ if needed
        handlers.append(logging.FileHandler(path, encoding="utf-8"))
 
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )
    
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)