"""The one error every aggregator client raises.

Callers that sync across providers catch ``ProviderError``, so a new
provider needs no new ``except`` clause anywhere.
"""


class ProviderError(RuntimeError):
    """An aggregator API error (``error_code`` carries the machine-readable
    reason - the HTTP status when nothing better is available)."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        # The reason alone, for a person to read; ``str()`` adds the code.
        self.message = message
        super().__init__(f"{error_code}: {message}")


def failure_text(exc: BaseException) -> str:
    """A failure in words for a person: a provider's own reason, else what
    kind of error stopped it. Never Python's own text, which a bank card
    showed as "Expecting value: line 1 column 1"; never blank, which a
    timeout's text is (#532). The whole error is in the log."""
    reason = getattr(exc, "message", None)
    if reason:
        return str(reason)[:500]
    return f"The sync stopped on an error ({type(exc).__name__}). It is tried again with the next sync."
