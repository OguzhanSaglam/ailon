from typing import Any


class AppError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, details: dict[str, Any] | None = None, headers: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.details, self.headers = details or {}, headers or {}


def not_found(what: str, code: str = "NOT_FOUND") -> AppError:
    return AppError(code, f"{what} bulunamadı.", 404)


def invalid(message: str, **details: Any) -> AppError:
    return AppError("VALIDATION_ERROR", message, 400, details)


def denied(message: str = "Bu işlem için yetkiniz yok.", **details: Any) -> AppError:
    return AppError("PERMISSION_DENIED", message, 403, details)


def conflict(message: str, **details: Any) -> AppError:
    return AppError("CONFLICT", message, 409, details)
