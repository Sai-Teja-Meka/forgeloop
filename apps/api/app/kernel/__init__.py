"""The sealed kernel.

Pure, single-purpose, individually verified functions. See README.md in this
directory for the seal rules. Atoms are re-exported here as they land.
"""

from .errors import KernelError, ParseError, ProviderError, UnsupportedFormatError
from .ports import ChatProvider, Embedder, VectorSearch
from .types import (
    Answer,
    Chunk,
    ChunkingConfig,
    Citation,
    CitedAnswer,
    DocKind,
    Document,
    GenerationConfig,
    Harness,
    Prompt,
    PromptConfig,
    ProviderName,
    QueryConfig,
    QueryResult,
    RetrievalConfig,
    RetrievalFilters,
    ScoredChunk,
    Usage,
    Vector,
)

__all__ = [
    "Answer",
    "ChatProvider",
    "Chunk",
    "ChunkingConfig",
    "Citation",
    "CitedAnswer",
    "DocKind",
    "Document",
    "Embedder",
    "GenerationConfig",
    "Harness",
    "KernelError",
    "ParseError",
    "Prompt",
    "PromptConfig",
    "ProviderError",
    "ProviderName",
    "QueryConfig",
    "QueryResult",
    "RetrievalConfig",
    "RetrievalFilters",
    "ScoredChunk",
    "UnsupportedFormatError",
    "Usage",
    "Vector",
    "VectorSearch",
]
