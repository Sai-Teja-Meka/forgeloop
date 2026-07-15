"""Kernel exceptions."""


class KernelError(Exception):
    """Base for all kernel failures."""


class UnsupportedFormatError(KernelError):
    """The file extension is not one the kernel can parse."""


class ParseError(KernelError):
    """The file could not be converted to usable text."""


class ProviderError(KernelError):
    """An LLM provider call failed after retries."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class EvaluatorError(KernelError):
    """An evaluation run could not produce a trustworthy outcome."""


class JudgeParseError(EvaluatorError):
    """The judge's verdict was malformed; refusing to invent a score."""


class IncomparableReportsError(EvaluatorError):
    """Two eval outcomes have different evaluator config hashes."""


class GateError(KernelError):
    """The promotion gate received inputs it must not decide on."""
