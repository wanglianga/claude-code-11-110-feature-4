"""领域错误：携带 HTTP 状态码，路由层统一转换。"""
from __future__ import annotations


class DomainError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
