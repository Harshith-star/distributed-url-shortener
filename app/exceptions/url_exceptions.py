"""Domain-specific exceptions for URL operations."""


class URLException(Exception):
    def __init__(self, message: str = "URL error") -> None:
        self.message = message
        super().__init__(message)


class URLNotFoundException(URLException):
    pass


class URLExpiredException(URLException):
    pass


class URLOwnershipException(URLException):
    pass


class AliasAlreadyExistsException(URLException):
    pass


class RateLimitExceededException(Exception):
    def __init__(
        self,
        message: str = "Rate limit exceeded",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message
        self.headers = headers or {"Retry-After": "60"}
        super().__init__(message)


class RateLimiterUnavailableException(Exception):
    """Redis is down and the policy is configured to fail closed."""

    def __init__(
        self,
        message: str = "Service temporarily unavailable. Please try again shortly.",
    ) -> None:
        self.message = message
        super().__init__(message)
