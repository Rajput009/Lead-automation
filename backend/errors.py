"""Application error types and centralised JSON error handlers.

Every API failure leaves the service as one of the handlers below, so clients
always receive a machine-readable JSON body with a stable ``code``.
"""
from __future__ import annotations

import logging
import sqlite3

from flask import Flask, current_app, jsonify
from werkzeug.exceptions import HTTPException

from .scoring import ModelUnavailableError

logger = logging.getLogger("estateiq.api")


class ApiError(Exception):
    """A deliberate, client-facing API failure (validation, auth, conflict, ...)."""

    def __init__(self, message: str, status: int = 400, headers: dict[str, str] | None = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.headers = headers or {}
        self.code = code or _default_code(status)


_ERROR_CODES = {
    400: "invalid_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "unprocessable_entity",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def _default_code(status: int) -> str:
    return _ERROR_CODES.get(status, "error")


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ModelUnavailableError)
    def handle_model_unavailable(error: ModelUnavailableError):
        logger.warning("Scoring model unavailable: %s", error)
        return jsonify({"message": str(error), "code": "model_unavailable"}), 503

    @app.errorhandler(ApiError)
    def handle_api_error(error: ApiError):
        response = jsonify({"message": error.message, "code": error.code})
        response.status_code = error.status
        for name, value in error.headers.items():
            response.headers[name] = value
        return response

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        status = error.code or 500
        return jsonify({"message": error.description or "Request failed.", "code": _default_code(status)}), status

    @app.errorhandler(sqlite3.IntegrityError)
    def handle_integrity_error(error: sqlite3.IntegrityError):
        current_app.logger.info("Rejected conflicting database write: %s", error)
        return jsonify({"message": "The request conflicts with an existing record or violates a data rule.", "code": "conflict"}), 409

    @app.errorhandler(Exception)
    def handle_unexpected_error(error: Exception):
        # Re-raise during tests so failures surface with a traceback instead of a 500 body.
        if current_app.testing:
            raise error
        logger.exception("Unhandled EstateIQ API error")
        return jsonify({"message": "An unexpected server error occurred.", "code": "internal_error"}), 500
