"""Speech-to-text with word timings (mlx-whisper, faster-whisper, hosted APIs).

Public interface::

    from buckclips.transcribe import TRANSCRIBE, create_backend, TranscriptionBackend
"""

from buckclips.transcribe.backends import (
    BackendUnavailableError,
    ChunkResult,
    TranscriptionBackend,
    auto_backend_name,
    create_backend,
)
from buckclips.transcribe.stage import TRANSCRIBE

__all__ = [
    "TRANSCRIBE",
    "BackendUnavailableError",
    "ChunkResult",
    "TranscriptionBackend",
    "auto_backend_name",
    "create_backend",
]
