# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-130840 防护形态。
# 结构仿照 BISHENG v3.0.2 的 core/config/settings.py（只取核验脚本所需最小面），
# 全部内容为本仓合成，不含任何上游原文整段复制；位于 tests/fixtures/synthetic_*
# 属 gitleaks allowlist 覆盖范围（CLAUDE.md 第 5 节）。
"""Synthetic settings module (not real upstream code)."""


class Settings:
    # SYNTHETIC F072: no shipped default. Empty means "generate once and keep
    # in the config table" (upstream-safe design; see synthetic jwt_secret module).
    jwt_secret: str = ""


settings = Settings()
