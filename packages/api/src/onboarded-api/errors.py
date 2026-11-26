"""
Domain errors. Services raise these; main.py maps each to one HTTP status and
an RFC 9457 problem+json body, so no router builds error responses by hand.
"""


class ApiError(Exception):
    status = 500
    title = "Internal error"

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFound(ApiError):
    status, title = 404, "Not found"


class BadRequest(ApiError):
    status, title = 400, "Bad request"


class Forbidden(ApiError):
    """Request is understood but refused by policy (path outside scan roots, exec disabled)."""
    status, title = 403, "Forbidden"


class ConfirmationRequired(ApiError):
    """Destructive script without X-Onboarded-Confirm."""
    status, title = 428, "Confirmation required"


class Unavailable(ApiError):
    """A dependency (database driver, database) cannot be reached."""
    status, title = 503, "Service unavailable"
