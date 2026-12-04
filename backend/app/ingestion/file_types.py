"""Re-export magic-byte file detection from ``app.pipelines.file_router``."""

from app.pipelines.file_router import (
    CSV,
    JPEG,
    KINDS_BY_MIME,
    PDF,
    PNG,
    TIFF,
    XLS,
    XLSX,
    FileCategory,
    FileKind,
    RoutedFile,
    detect_file_kind,
    route_file,
)

__all__ = [
    "CSV",
    "FileCategory",
    "FileKind",
    "JPEG",
    "KINDS_BY_MIME",
    "PDF",
    "PNG",
    "RoutedFile",
    "TIFF",
    "XLS",
    "XLSX",
    "detect_file_kind",
    "route_file",
]
