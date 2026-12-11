# -*- coding: utf-8 -*-
"""tests/test_nginx_gate.py —— C-4 Nginx 40301 门禁断言的 pytest 用例（Phase 1C 分支 deploy；
Phase 1D 分支 deploy 增补：member-admin 静态接入 NG-20/21/22 的非空转用例与 canary 等价性守卫）。

与 scripts/assert_nginx_40301.py 口径一致（验收 B4），并内置 ON/OFF 双向
负样本（证明断言真的在起作用，不是恒真断言）：

- ON（正例）：deploy/nginx/jty-ai.conf 全部通过（B1）；
- OFF（反例）：
  * tests/fixtures/synthetic_nginx_canary.conf（缺 403 块）必须被拦截（B2 非空转）；
  * 注释混淆样本：注释写满 403 要素但正文无拦截块 —— 证明断言不跨注释命中；
  * 响应体篡改样本：正文有 403 块但报文改一字 —— 证明逐字比对生效；
  * 结尾斜杠剥离样本：proxy_pass 无结尾斜杠 —— 证明 K3 剥前缀断言生效；
  * 内网 IP 样本：注入合成内网地址 —— 证明红线 7 检查生效。

Phase 1D 增补（验收 D3）：
  * 缺 member-admin location 的派生配置：断言脚本对其退出非 0 且失败项含 NG-20；
  * ops-dashboard 静态目录偏离统一口径：NG-21 可失败（且 NG-20 不受牵连）；
  * member-admin try_files 回退目标越出 /apps/member-admin/ 前缀：NG-22 可失败；
  * canary 等价性守卫：canary ≡ 主配置剔除 403 块（注释/空行不敏感），
    防止主配置演进后 canary 漂移导致反例口径失真。

导入纪律：断言脚本以 importlib 唯一模块名加载（不向 pytest 注入通用顶层名）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "assert_nginx_40301.py"
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"
CANARY_CONF = REPO_ROOT / "tests" / "fixtures" / "synthetic_nginx_canary.conf"

# NG-08b（拦截正则须覆盖 /workspace/ 前缀）同属 403 拦截面：拦截块缺失时它必然失败，
# 不纳入的话 canary 的失败项会被误判为「超出 403 拦截面」。
GATE_403_FINGERPRINTS = {
    "NG-06-403-BLOCK-PATHS",
    "NG-07-403-DEFAULT-TYPE",
    "NG-08-403-RESPONSE-BODY",
    "NG-08b-403-COVERS-WORKSPACE-PREFIX",
}


def _load_script():
    """以唯一模块名加载断言脚本（避免顶层名冲突；conftest 守卫兼容）。"""
    spec = importlib.util.spec_from_file_location("jty_assert_nginx_40301", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _strip_full_line_comments(text: str) -> str:
    """剔除整行 # 注释（与生成 canary 时的口径一致，仅用于样本构造）。"""
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


# ---------------------------------------------------------------------------
# B1 / B2 主口径
# ---------------------------------------------------------------------------
def test_b1_main_conf_passes():
    """B1：真实 conf 全部断言通过，main() 退出码 0。"""
    module = _load_script()
    assert module.main([]) == 0
    fails = module.run_checks(MAIN_CONF.read_text(encoding="utf-8"))
    assert fails == [], f"正例不得有失败项：{fails}"


def test_b2_canary_fails_nonzero():
    """B2：缺 403 块的 canary 反例必须被拦截，main(['--canary']) 退出码非 0。"""
    module = _load_script()
    assert module.main(["--canary"]) == 1  # 1 = 反例被拦截（验收期望的非 0 形态）


# ---------------------------------------------------------------------------
# canary 结构性证明（反例是「真缺 403 块」，不是断言空转）
# ---------------------------------------------------------------------------
def test_canary_misses_403_block_while_main_has_it():
    """canary 剔除注释后无任何 403 要素；正例剔除注释后有且恰有一套 403 块。"""
    module = _load_script()
    main_code = module.strip_nginx_comments(MAIN_CONF.read_text(encoding="utf-8"))
    canary_code = module.strip_nginx_comments(CANARY_CONF.read_text(encoding="utf-8"))

    assert "api/v1/" in main_code
    assert "(linsight/tasks|linsight/skills|mcp/stdio|validate/code)" in main_code
    assert "40301" in main_code
    # 反例：正文层面零残留
    assert "api/v1/" not in canary_code
    assert "linsight/tasks" not in canary_code
    assert "40301" not in canary_code
    assert "default_type application/json" not in canary_code


def test_canary_fails_only_on_403_gate():
    """canary 的失败项必须恰落在 403 拦截面指纹上（其余断言与正例等价通过）。"""
    module = _load_script()
    fails = module.run_checks(CANARY_CONF.read_text(encoding="utf-8"))
    fail_prints = {fp for fp, _ in fails}
    assert fail_prints, "canary 必须被拦截"
    assert fail_prints <= GATE_403_FINGERPRINTS, (
        f"canary 失败项超出 403 拦截面（说明反例样本破坏了其他要素）：{fail_prints}"
    )
    assert fail_prints & GATE_403_FINGERPRINTS, "失败项必须含 403 相关指纹"


# ---------------------------------------------------------------------------
# OFF 反向沙箱：证明各断言真的可失败（非恒真）
# ---------------------------------------------------------------------------
def test_comment_confusion_sample_still_fails():
    """注释写满 403 要素、正文无拦截块的合成样本必须失败（不跨注释命中）。"""
    module = _load_script()
    trap = "\n".join([
        "server {",
        "    listen 443 ssl http2;",
        "    server_name ai.jty.internal;",
        "    client_max_body_size 200M;",
        "    # location ~* ^/(workspace/)?api/v1/(linsight/tasks|linsight/skills|mcp/stdio|validate/code)",
        "    # default_type application/json;",
        "    # return 403 '{\"status_code\":40301,\"status_message\":\"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用\"}';",
        "}",
    ])
    fails = dict(module.run_checks(trap))
    assert "NG-06-403-BLOCK-PATHS" in fails, "注释中的拦截块不得算命中（必须失败）"


def test_tampered_403_body_fails():
    """正文有 403 块但响应体被篡改一字（桌面端 → 服务器端）必须逐字比对失败。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    tampered = raw.replace(
        '{"status_code":40301,"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}',
        '{"status_code":40301,"status_message":"企业技能执行仅限服务器端远程调用，Web 端已禁用"}',
    )
    assert tampered != raw, "篡改样本构造失败"
    fails = dict(module.run_checks(tampered))
    assert "NG-08-403-RESPONSE-BODY" in fails, "响应体逐字比对必须能抓住篡改"


def test_missing_trailing_slash_on_ext_api_fails():
    """proxy_pass 去掉结尾斜杠（不剥 /ext-api 前缀）必须失败（K3）。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    broken = raw.replace("proxy_pass http://jty_extensions/;", "proxy_pass http://jty_extensions;")
    assert broken != raw, "负样本构造失败"
    fails = dict(module.run_checks(broken))
    assert "NG-13-EXT-API-PREFIX-STRIP" in fails, "结尾斜杠剥前缀断言必须可失败"


def test_private_ip_sample_fails():
    """注入合成内网地址的文本必须触发红线 7 检查失败。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    injected = raw.replace("server_name ai.jty.internal;", "server_name ai.jty.internal 192.168.10.25;")
    fails = dict(module.run_checks(injected))
    assert "NG-18-NO-REAL-IP" in fails, "内网 IP 检查必须可失败"


def test_main_conf_has_no_private_ip():
    """正例：真实 conf 全文（含注释）无私网/loopback 地址。"""
    module = _load_script()
    hits = module.PRIVATE_IP_RE.findall(MAIN_CONF.read_text(encoding="utf-8"))
    assert hits == [], f"真实 conf 不得出现内网/loopback IP：{hits}"


# ---------------------------------------------------------------------------
# Phase 1D（验收 D3）：member-admin 静态接入 NG-20/21/22 非空转 + canary 等价守卫
# ---------------------------------------------------------------------------
def _remove_location_block(text: str, marker: str) -> str:
    """按行删除包含 marker 的 location 块（花括号配对计数，仅用于测试样本派生）。

    只在「目标行包含 marker 且以 { 结尾」时进入跳过态；块体无嵌套块时天然
    正确，嵌套块靠计数兜底。不修改其他任何行。
    """
    out: list[str] = []
    skipping = False
    depth = 0
    for line in text.splitlines():
        if not skipping and marker in line and line.rstrip().endswith("{"):
            skipping = True
            depth = line.count("{") - line.count("}")
            continue
        if skipping:
            depth += line.count("{") - line.count("}")
            if depth <= 0:
                skipping = False
            continue
        out.append(line)
    return "\n".join(out)


def _normalize_code_lines(text: str) -> list[str]:
    """正文化：去整行注释、去空行、去行尾空白（用于 canary 等价性比较）。"""
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.rstrip()
        if not stripped or stripped.lstrip().startswith("#"):
            continue
        lines.append(stripped)
    return lines


def test_missing_member_admin_location_fails_with_ng20(tmp_path):
    """Phase 1D D3 非空转：派生一份缺 member-admin location 的配置，
    断言脚本必须对其退出非 0，且失败项含 NG-20（member-admin location 断言）。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    assert "location /apps/member-admin/" in module.strip_nginx_comments(raw), (
        "正样本前提不成立：主配置应当含 member-admin location"
    )
    derived = _remove_location_block(raw, "/apps/member-admin/")
    assert "location /apps/member-admin/" not in module.strip_nginx_comments(derived), (
        "负样本构造失败：派生配置应已剔除 member-admin location"
    )
    # 失败项层面：必须含 NG-20
    fails = module.run_checks(derived)
    fail_prints = {fp for fp, _ in fails}
    assert fail_prints, "缺 member-admin location 的派生配置必须被拦截"
    assert any(fp.startswith("NG-20") for fp in fail_prints), (
        f"失败项必须含 NG-20（member-admin location 断言）：{sorted(fail_prints)}"
    )
    # 退出码层面：把派生配置作为断言脚本目标真实跑一遍 main()，退出码必须非 0
    derived_path = tmp_path / "derived_missing_member_admin.conf"
    derived_path.write_text(derived, encoding="utf-8")
    original_target = module.MAIN_CONF
    try:
        module.MAIN_CONF = derived_path
        rc = module.main([])
    finally:
        module.MAIN_CONF = original_target
    assert rc != 0, f"断言脚本对缺 member-admin location 的配置必须退出非 0，实际 {rc}"


def test_inconsistent_app_static_dir_fails_with_ng21():
    """Phase 1D：ops-dashboard 静态目录偏离三应用统一口径时 NG-21 必须失败；
    同时 NG-20（member-admin 逐字）不受牵连 —— 证明 NG-21 独立生效而非恒真。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    tampered = raw.replace(
        "alias /usr/share/nginx/jty-apps/ops-dashboard/dist/;",
        "alias /usr/share/nginx/jty-apps/ops-dashboard/build/;",
    )
    assert tampered != raw, "负样本构造失败"
    fails = dict(module.run_checks(tampered))
    assert any(fp.startswith("NG-21") for fp in fails), (
        f"静态目录口径一致性断言必须可失败：{sorted(fails)}"
    )
    assert not any(fp.startswith("NG-20") for fp in fails), (
        "member-admin 逐字断言不应受 ops-dashboard 篡改影响"
    )


def test_member_admin_fallback_outside_prefix_fails_with_ng22():
    """Phase 1D：member-admin try_files 回退目标越出 /apps/member-admin/ 前缀时
    NG-22 必须失败（SPA 回退不得落到其他应用边界）。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    tampered = raw.replace(
        "try_files $uri $uri/ /apps/member-admin/index.html;",
        "try_files $uri $uri/ /index.html;",
    )
    assert tampered != raw, "负样本构造失败"
    fails = dict(module.run_checks(tampered))
    assert any(fp.startswith("NG-22") for fp in fails), (
        f"回退目标前缀断言必须可失败：{sorted(fails)}"
    )


def test_ng08b_main_conf_covers_workspace_prefix():
    """NG-08b 正例：主配置的拦截正则必须同时覆盖 /api/v1/ 与 /workspace/api/v1/ 两前缀。"""
    module = _load_script()
    fails = dict(module.run_checks(MAIN_CONF.read_text(encoding="utf-8")))
    assert "NG-08b-403-COVERS-WORKSPACE-PREFIX" not in fails, (
        f"主配置的拦截正则未覆盖工作台前缀：{fails.get('NG-08b-403-COVERS-WORKSPACE-PREFIX')}"
    )


def test_ng08b_fails_when_regex_misses_workspace_prefix():
    """NG-08b 反例：把拦截正则换回只匹配 ^/api/v1/ 的旧形态，必须失败且失败项含 NG-08b。

    证明 NG-08b 不是恒真断言：旧正则下 /workspace/api/v1/linsight/tasks 不被拦截。
    """
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    narrowed = raw.replace("location ~* ^/(workspace/)?api/v1/", "location ~* ^/api/v1/")
    assert narrowed != raw, "负样本构造失败"
    fails = dict(module.run_checks(narrowed))
    assert "NG-08b-403-COVERS-WORKSPACE-PREFIX" in fails, (
        f"拦截正则未覆盖工作台前缀时 NG-08b 必须失败（断言空转）：{sorted(fails)}"
    )


def test_ng08b_rejects_regex_that_only_matches_workspace_prefix():
    """NG-08b 反例（另一侧）：拦截正则只覆盖 /workspace/ 前缀而漏掉 /api/v1/ 同样必须失败。"""
    module = _load_script()
    raw = MAIN_CONF.read_text(encoding="utf-8")
    narrowed = raw.replace("location ~* ^/(workspace/)?api/v1/", "location ~* ^/workspace/api/v1/")
    assert narrowed != raw, "负样本构造失败"
    fails = dict(module.run_checks(narrowed))
    assert "NG-08b-403-COVERS-WORKSPACE-PREFIX" in fails, (
        f"拦截正则漏掉 /api/v1/ 前缀时 NG-08b 必须失败（断言空转）：{sorted(fails)}"
    )


def test_canary_equals_main_minus_403_block():
    """canary 等价性守卫：主配置剔除 403 拦截块后（注释/空行不敏感）必须与
    canary 正文一致 —— 防止主配置演进后 canary 漂移、反例口径失真
    （canary 若落后于主配置，canary 模式的失败项将不再「恰为 403 拦截面」）。"""
    module = _load_script()
    main_raw = MAIN_CONF.read_text(encoding="utf-8")
    canary_raw = CANARY_CONF.read_text(encoding="utf-8")
    main_minus_403 = _remove_location_block(main_raw, "api/v1/")
    assert _normalize_code_lines(main_minus_403) == _normalize_code_lines(canary_raw), (
        "canary 已与主配置漂移：请按「主配置剔除 403 拦截块（含其注释）」重新生成本合成夹具"
    )
