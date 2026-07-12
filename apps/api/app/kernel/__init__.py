"""The sealed kernel.

Pure, single-purpose, individually verified functions. See README.md in this
directory for the seal rules. Atoms are re-exported here as they land.
"""

from .build_prompt import BEGIN_DATA, END_DATA, build_prompt
from .chunk import chunk, chunk_hash
from .cite import cite
from .embed import embed
from .errors import KernelError, ParseError, ProviderError, UnsupportedFormatError
from .generate import DEFAULT_MAX_TOKENS, generate
from .parse import parse
from .pipeline import answer_question
from .ports import ChatProvider, Embedder, VectorSearch
from .retrieve import retrieve
from .rewrite_query import rewrite_query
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
    "BEGIN_DATA",
    "DEFAULT_MAX_TOKENS",
    "END_DATA",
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
    "answer_question",
    "build_prompt",
    "chunk",
    "chunk_hash",
    "cite",
    "embed",
    "generate",
    "parse",
    "retrieve",
    "rewrite_query",
]
