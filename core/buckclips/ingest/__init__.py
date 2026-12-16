"""Get a source's metadata, analysis media and chat into the workspace.

Public interface::

    from buckclips.ingest import INGEST_STAGES, IngestError, import_chat_file
"""

from buckclips.ingest.errors import IngestError
from buckclips.ingest.stages import (
    ANALYSIS,
    CHAT,
    INGEST_STAGES,
    PROBE,
    import_chat_file,
    is_local_source,
)

__all__ = [
    "ANALYSIS",
    "CHAT",
    "INGEST_STAGES",
    "PROBE",
    "IngestError",
    "import_chat_file",
    "is_local_source",
]
