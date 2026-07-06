"""
统一错误响应。

所有业务异常继承 APIError，FastAPI 的全局 handler 会把它们转为
{ "error": { "code": "...", "message": "..." } } 格式。
"""

from __future__ import annotations

from typing import Any


class APIError(Exception):
    """所有业务错误的基类。"""

    status_code: int = 400
    code: str = "bad_request"
    message: str = "Bad request"

    def __init__(self, message: str | None = None, **detail: Any) -> None:
        if message:
            self.message = message
        self.detail = detail
        super().__init__(self.message)

    def to_response(self) -> dict[str, Any]:
        body: dict[str, Any] = {"error": {"code": self.code, "message": self.message}}
        if self.detail:
            body["error"]["detail"] = self.detail
        return body


# ---- 认证类 ----

class AuthenticationError(APIError):
    status_code = 401
    code = "unauthenticated"
    message = "Authentication required"


class InvalidCredentialsError(APIError):
    status_code = 401
    code = "invalid_credentials"
    message = "Invalid email or password"


class TokenExpiredError(APIError):
    status_code = 401
    code = "token_expired"
    message = "Token has expired"


class InvalidTokenError(APIError):
    status_code = 401
    code = "invalid_token"
    message = "Invalid token"


class PermissionDeniedError(APIError):
    status_code = 403
    code = "permission_denied"
    message = "You do not have permission to access this resource"


# ---- 资源类 ----

class NotFoundError(APIError):
    status_code = 404
    code = "not_found"
    message = "Resource not found"


class ConflictError(APIError):
    status_code = 409
    code = "conflict"
    message = "Resource already exists"


class ValidationError(APIError):
    status_code = 422
    code = "validation_error"
    message = "Validation failed"


# ---- 配额类 ----

class QuotaExceededError(APIError):
    status_code = 429
    code = "quota_exceeded"
    message = "Quota exceeded"


class RateLimitError(APIError):
    status_code = 429
    code = "rate_limit_exceeded"
    message = "Rate limit exceeded"

    def __init__(self, retry_after: int = 60, message: str | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(message=message or f"Rate limit exceeded. Retry after {retry_after}s")


# ---- 注册被禁用 ----

class RegistrationDisabledError(APIError):
    status_code = 403
    code = "registration_disabled"
    message = "Registration is currently disabled"


# ---- 邮箱未验证 ----

class EmailVerificationRequiredError(APIError):
    status_code = 403
    code = "email_verification_required"
    message = "Email verification required. Please check your email."
