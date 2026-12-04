"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from app.db.models.document import Document
from app.db.models.document_file import DocumentFile
from app.db.models.embedding import Embedding
from app.db.models.extraction import Extraction
from app.db.models.page import DocumentPage
from app.db.models.processing_history import ProcessingHistory
from app.db.models.user import User
from app.db.models.validation_issue import ValidationIssue

__all__ = [
    "Document",
    "DocumentFile",
    "DocumentPage",
    "Embedding",
    "Extraction",
    "ProcessingHistory",
    "User",
    "ValidationIssue",
]
