"""Translate domain failures at the HTTP boundary."""

from functools import wraps

from fastapi import HTTPException, Request, Response, status
from fastapi.exception_handlers import http_exception_handler

from core.data import get_fund_data
from core.errors import DomainError, FundNavUnavailableError, InvalidInputError


def _http_exception(error: DomainError) -> HTTPException:
    status_code = (
        status.HTTP_400_BAD_REQUEST
        if isinstance(error, (InvalidInputError, FundNavUnavailableError))
        else status.HTTP_500_INTERNAL_SERVER_ERROR
    )
    return HTTPException(status_code=status_code, detail=str(error))


async def handle_domain_error(request: Request, error: DomainError) -> Response:
    return await http_exception_handler(request, _http_exception(error))


@wraps(get_fund_data)
def get_fund_data_for_http(*args, **kwargs):
    """Present data failures before the routes handle them or form a fallback."""
    try:
        return get_fund_data(*args, **kwargs)
    except DomainError as error:
        raise _http_exception(error) from error
