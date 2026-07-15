"""The sealed kernel.

Pure, single-purpose, individually verified functions. See README.md in this
directory for the seal rules. Atoms are re-exported here as they land.
"""

from .build_prompt import BEGIN_DATA, END_DATA, build_prompt
from .chunk import chunk, chunk_hash
from .cite import cite
from .embed import embed
from .errors import (
    EvaluatorError,
    IncomparableReportsError,
    JudgeParseError,
    KernelError,
    ParseError,
    ProviderError,
    UnsupportedFormatError,
)
from .evaluator import (
    DEFAULT_BUDGETS,
    DEFAULT_WEIGHTS,
    EvalOutcome,
    EvaluatorBudgets,
    EvaluatorConfig,
    EvaluatorWeights,
    GoldenSpec,
    ItemEval,
    assert_comparable,
    deterministic_checks,
    evaluate_golden_set,
    evaluator_config_hash,
    fact_present,
    judge_item,
    load_rubric,
)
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
    "DEFAULT_BUDGETS",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_WEIGHTS",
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
    "EvalOutcome",
    "EvaluatorBudgets",
    "EvaluatorConfig",
    "EvaluatorError",
    "EvaluatorWeights",
    "GenerationConfig",
    "GoldenSpec",
    "Harness",
    "IncomparableReportsError",
    "ItemEval",
    "JudgeParseError",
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
    "assert_comparable",
    "build_prompt",
    "chunk",
    "chunk_hash",
    "cite",
    "deterministic_checks",
    "embed",
    "evaluate_golden_set",
    "evaluator_config_hash",
    "fact_present",
    "generate",
    "judge_item",
    "load_rubric",
    "parse",
    "retrieve",
    "rewrite_query",
]
