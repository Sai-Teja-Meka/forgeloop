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
