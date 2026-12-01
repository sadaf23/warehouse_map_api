from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class StockConflict(Exception):
    """Raised by the service layer when the current warehouse state forbids an
    otherwise well-formed operation (e.g. destination already occupied)."""

    def __init__(self, message: str, field: str | None = None, code: str = "conflict"):
        super().__init__(message)
        self.message = message
        self.field = field
        self.code = code


def exception_handler(exc, context):
    if isinstance(exc, StockConflict):
        body = {"detail": exc.message, "code": exc.code}
        if exc.field:
            body[exc.field] = [exc.message]
        return Response(body, status=status.HTTP_409_CONFLICT)
    return drf_exception_handler(exc, context)
