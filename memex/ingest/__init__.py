"""INGEST pillar — Passive capture from digital sources."""

from .base import BaseIngestor
from .browser import BrowserIngestor
from .clipboard import ClipboardIngestor
from .filesystem import FilesystemIngestor
from .queue import IngestionQueue
from .terminal import TerminalIngestor

__all__ = [
    "BaseIngestor",
    "IngestionQueue",
    "FilesystemIngestor",
    "BrowserIngestor",
    "TerminalIngestor",
    "ClipboardIngestor",
]
