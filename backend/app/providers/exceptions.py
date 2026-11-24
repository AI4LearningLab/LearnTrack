"""Normalised provider errors. `retryable` drives the bounded retry loop in base.py."""
from __future__ import annotations


class ProviderError(Exception):
    retryable = False

    def __init__(self, message: str, *, provider: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class ConfigurationError(ProviderError):
    """Missing key, empty model id, unknown provider. Never retried."""


class AuthenticationFailed(ProviderError):
    pass


class InvalidModel(ProviderError):
    pass


class BadRequest(ProviderError):
    pass


class UnsupportedParameterError(ProviderError):
    """A generation parameter the target model/provider does not accept (handled explicitly)."""


class RateLimited(ProviderError):
    retryable = True


class ProviderTimeout(ProviderError):
    retryable = True


class ProviderUnavailable(ProviderError):
    """Network failure or 5xx."""

    retryable = True


class RefusalError(ProviderError):
    pass


def is_transport_error(err: object) -> bool:
    """D-070: quota, timeout, network/5xx. These say nothing about the model's behaviour, so an experiment
    item that met one is FAILED and retried rather than stored as a model failure."""
    return isinstance(err, (RateLimited, ProviderTimeout, ProviderUnavailable))


class TruncatedOutput(ProviderError):
    pass


class MalformedResponse(ProviderError):
    """Structured output failed schema validation. Never converted into accepted evidence."""
