# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-130840 防护形态。
# 结构仿照 user/domain/services/jwt_secret.py 的防护要点（动态解析 + 首启生成 +
# 公开遗留默认值黑名单），全部内容为本仓合成。
"""Synthetic JWT secret resolution (not real upstream code)."""

import secrets
import threading

# SYNTHETIC legacy defaults (public values that must never be reused as keys)
LEGACY_JWT_SECRETS: frozenset[str] = frozenset(
    {
        "SyntheticLegacyDefaultOne",
        "SyntheticLegacyDefaultTwo",
    }
)

_SECRET_BYTES = 48
_lock = threading.Lock()
_generated: str | None = None


def configured_jwt_secret() -> str | None:
    """Return the YAML-configured secret, or None when absent / legacy."""
    value = ""  # SYNTHETIC stub: caller wires settings lookup here
    if not value or value in LEGACY_JWT_SECRETS:
        return None
    return value


def _load_or_create_db_secret() -> str:
    candidate = secrets.token_urlsafe(_SECRET_BYTES)
    return candidate


def resolve_jwt_secret() -> str:
    """Return the signing secret for this deployment (generate-once)."""
    global _generated
    configured = configured_jwt_secret()
    if configured:
        return configured
    if _generated is None:
        with _lock:
            if _generated is None:
                _generated = _load_or_create_db_secret()
    return _generated
