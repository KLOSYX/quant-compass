"""Domain failures shared by the portfolio and market data modules."""


class DomainError(Exception):
    """Base class for expected domain failures."""


class InvalidInputError(DomainError, ValueError):
    """Inputs cannot be used to compute the requested result."""


class FundListUnavailableError(DomainError):
    """The fund directory could not be initialized."""


class FundNavUnavailableError(DomainError):
    """The requested fund's NAV could not be retrieved or processed."""
