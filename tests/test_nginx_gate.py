# -*- coding: utf-8 -*-
"""tests/test_nginx_gate.py —— C-4 Nginx 40301 门禁断言的 pytest 用例（Phase 1C 分支 deploy）。

与 scripts/assert_nginx_40301.py 口径一致（验收 B4），并内置 ON/OFF 双向
负样本（证明断言真的在起作用，不是恒真断言）：

- ON（正例）：deploy/nginx/jty-ai.conf 全部通过（B1）；
- OFF（反例）：
  * tests/fixtures/synthetic_nginx_canary.conf（缺 403 块）必须被拦截（B2 非空转）；
  * 注释混淆样本：注释写满 403 要素但正文无拦截块 —— 证明断言不跨注释命中；
  * 响应体篡改样本：正文有 403 块但报文改一字 —— 证明逐字比对生效；
  * 结尾斜杠剥离样本：proxy_pass 无结尾斜杠 —— 证明 K3 剥前缀断言生效；
  * 内网 IP 样本：注入合成内网地址 —— 证明红线 7 检查生效。

导入纪律：断言脚本以 importlib 唯一模块名加载（不向 pytest 注入通用顶层名）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "assert_nginx_40301.py"
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"
CANARY_CONF = REPO_ROOT / "tests" / "fixtures" / "synthetic_nginx_canary.conf"

GATE_403_FINGERPRINTS = {"NG-06-403-BLOCK-PATHS", "NG-07-403-DEFAULT-TYPE", "NG-08-403-RESPONSE-BODY"}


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

    assert "^/api/v1/" in main_code
    assert "(linsight/tasks|linsight/skills|mcp/stdio|validate/code)" in main_code
    assert "40301" in main_code
    # 反例：正文层面零残留
    assert "^/api/v1/" not in canary_code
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
        "    # location ~* ^/api/v1/(linsight/tasks|linsight/skills|mcp/stdio|validate/code)",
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
