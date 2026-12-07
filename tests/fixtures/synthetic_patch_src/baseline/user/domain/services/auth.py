# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-130840 装配点形态。
"""Synthetic auth service (not real upstream code)."""


class AuthJwt:
    def __init__(self) -> None:
        from bisheng.user.domain.services.jwt_secret import resolve_jwt_secret

        self.jwt_secret = resolve_jwt_secret()

    def create_access_token(self, subject: str) -> str:
        return f"token-for-{subject}"
