# -*- coding: utf-8 -*-
"""tests/test_semantic_catalog.py —— 语义口径文件契约用例（Phase 1C · 分支 A · 契约 K2）。

验收覆盖（派单 A3 口径的测试化 + 联动）：
- version 恰为 ``"2026.11"``、dialect 恰为 ``"mysql"``（红线 6 逐字）；
- ``allowed_views`` **恰为 6 个**授权视图（契约 K2 单源真值）；
- 每个视图含 ``rls_dept_column``、非空 ``metrics``、非空 ``pii_denylist_columns``；
- ``authorized_roles`` 非空且与 ``routers.smart_query.AUTHORIZED_ROLES`` 联动一致
  （契约 K3：路由角色键唯一来源即口径文件）；
- 从口径文件构建的门禁（``routers.smart_query.GATE``）对合法/违规样本行为正确
  （schema 与门禁联动不脱节）。

红线对应：红线 6（问数与审计——语义口径层）；全部口径 100% 脱敏合成。
"""

from __future__ import annotations

import importlib
import io
import sys
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# 路径常量（与 conftest 统一注入点一致；routers 为本仓专有包名，平铺导入安全）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

CATALOG_PATH = REPO_ROOT / "jty-extensions" / "config" / "semantic_catalog.yaml"

#: 契约 K2 单源真值：授权视图恰为 6 个
EXPECTED_VIEWS = {
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
    "v_jty_contract_summary",
    "v_jty_project_progress",
}

#: 契约 K2：4 个审计只读视图（宪法红线 6 逐字）
EXPECTED_AUDIT_VIEWS = {
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
}


def _load_catalog() -> dict:
    """加载语义口径文件（utf-8 显式编码，避免平台 locale 漂移）。"""
    with io.open(CATALOG_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ---------------------------------------------------------------------------
# 契约 K2：schema 形态（A3 口径的测试化）
# ---------------------------------------------------------------------------
def test_catalog_version_is_literal() -> None:
    """version 恰为 "2026.11"（红线 6 逐字校验项；字符串形态非数字）。"""
    catalog = _load_catalog()
    assert catalog["version"] == "2026.11"
    assert isinstance(catalog["version"], str)


def test_catalog_dialect_is_mysql() -> None:
    """dialect 恰为 mysql（门禁解析与编译方言）。"""
    assert _load_catalog()["dialect"] == "mysql"


def test_catalog_allowed_views_exactly_six() -> None:
    """allowed_views 恰为契约 K2 的 6 个视图（不多不少）。"""
    catalog = _load_catalog()
    assert set(catalog["allowed_views"]) == EXPECTED_VIEWS
    assert len(catalog["allowed_views"]) == 6


def test_catalog_covers_four_audit_views() -> None:
    """4 个审计只读视图（宪法红线 6）均在口径内。"""
    assert EXPECTED_AUDIT_VIEWS <= set(_load_catalog()["allowed_views"])


def test_catalog_every_view_has_required_fields() -> None:
    """每个视图必含 rls_dept_column / 非空 metrics / 非空 pii_denylist_columns。"""
    catalog = _load_catalog()
    for name, spec in catalog["allowed_views"].items():
        assert spec.get("rls_dept_column") == "dept_id", f"{name} 的 RLS 列必须是 dept_id"
        metrics = spec.get("metrics")
        assert isinstance(metrics, dict) and metrics, f"{name} 缺少 metrics"
        pii = spec.get("pii_denylist_columns")
        assert isinstance(pii, list) and pii, f"{name} 缺少 pii_denylist_columns"
        assert all(isinstance(c, str) and c for c in pii), f"{name} 的 PII 列含空项"


def test_catalog_authorized_roles_non_empty_and_synthetic() -> None:
    """authorized_roles 非空、全部为字符串角色键（契约 K3）。"""
    roles = _load_catalog().get("authorized_roles")
    assert isinstance(roles, list) and roles
    assert all(isinstance(r, str) and r for r in roles)


# ---------------------------------------------------------------------------
# 契约 K3 联动：路由角色键唯一来源即口径文件
# ---------------------------------------------------------------------------
def test_router_authorized_roles_match_catalog() -> None:
    """routers.smart_query.AUTHORIZED_ROLES 与口径文件 authorized_roles 一致。"""
    smart_query = importlib.import_module("routers.smart_query")
    assert set(smart_query.AUTHORIZED_ROLES) == set(_load_catalog()["authorized_roles"])


def test_router_audit_view_whitelist_is_catalog_subset() -> None:
    """审计路由的 4 视图白名单 ⊆ 口径 allowed_views（且恰为 4 个审计视图）。"""
    audit_views = importlib.import_module("routers.audit_views")
    assert set(audit_views.AUDIT_VIEW_NAMES) == EXPECTED_AUDIT_VIEWS
    assert set(audit_views.AUDIT_VIEW_NAMES) <= set(_load_catalog()["allowed_views"])


# ---------------------------------------------------------------------------
# 联动：由口径构建的门禁行为正确（schema 与门禁不脱节）
# ---------------------------------------------------------------------------
def test_gate_built_from_catalog_accepts_legal_sql() -> None:
    """从 routers.smart_query.GATE（口径构建）跑合法样本 → 放行 + LIMIT 注入。"""
    smart_query = importlib.import_module("routers.smart_query")
    result = smart_query.GATE.validate_and_rewrite(
        "SELECT dept_id, COUNT(*) AS cnt FROM v_jty_contract_summary GROUP BY dept_id",
        allowed_dept_ids=[3],
    )
    assert result.ok is True, result.violations
    assert result.safe_sql.lower().endswith("limit 500")


def test_gate_built_from_catalog_blocks_violation() -> None:
    """从口径构建的门禁对未授权表样本 → 拒绝。"""
    smart_query = importlib.import_module("routers.smart_query")
    result = smart_query.GATE.validate_and_rewrite(
        "SELECT user FROM mysql.user", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None


def test_gate_denylist_unions_every_view_pii() -> None:
    """门禁 PII 黑名单 = 全视图 pii_denylist_columns 的并集（口径单源）。"""
    catalog = _load_catalog()
    smart_query = importlib.import_module("routers.smart_query")
    union = set()
    for spec in catalog["allowed_views"].values():
        union |= set(spec["pii_denylist_columns"])
    assert smart_query.GATE.pii_denylist == union


def test_catalog_yaml_is_loadable_by_a3_command_form() -> None:
    """与验收命令 A3 等价的加载断言（路径以仓库根定位，与 cwd 无关）。"""
    with io.open(str(CATALOG_PATH), encoding="utf-8") as fh:
        loaded = yaml.safe_load(fh)
    assert loaded["version"] == "2026.11"
    assert set(loaded["allowed_views"]) == EXPECTED_VIEWS
