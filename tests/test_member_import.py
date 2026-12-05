# -*- coding: utf-8 -*-
"""tests/test_member_import.py —— 成员批量导入纯逻辑用例（Phase 1D · 分支 B · 契约 K2）。

验收覆盖：

- **模板**：UTF-8 BOM、CRLF、表头逐字 ``用户名,姓名,部门,角色,邮箱,手机号``，不含示例行；
- **解码与解析**：剥离 BOM；UTF-8 严格解码失败回退 GB18030；空文件 / 错表头 /
  UTF-16 / 超限 / 行数超限一律通俗中文拒绝；
- **逐行校验**：列数 → 用户名 → 姓名 → 部门 → 角色 → 邮箱 → 手机号，首个不合格项
  即判未通过，原因形如「第 N 行：…」（N 为物理行号，表头为第 1 行）；
- **查重**：系统中已存在（``第 7 行：用户名已存在``）、文件内重复（忽略大小写）；
- **预检零写入**：预检只调用后端只读方法（``preview_writes_nothing``）；
- **原子导入**：任一行失败则整批不写入（``import_atomic``）；
- **confirm_token**：``secrets.token_urlsafe(24)``、TTL 10 分钟、单次有效、绑定操作者；
- **静态红线**：三个交付文件零 ``random`` 依赖（镜像 CMD-B5）；后端 seam 源码零硬编码
  地址与凭据（红线 7）。

导入纪律与数据纪律：被测模块按生产路径平铺导入（专有包名 ``services.*``，非通用
顶层名，统一注入点由 ``tests/conftest.py`` 提供）；合成 CSV 夹具位于
``tests/fixtures/synthetic_member_import_*.csv``；内联构造的数据 100% 合成脱敏。
"""

from __future__ import annotations

import importlib
import re
import secrets
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# 被测模块（专有包名平铺导入；sys.path 注入点由 tests/conftest.py 统一提供）
# ---------------------------------------------------------------------------
member_import = importlib.import_module("services.member_import")
member_backend = importlib.import_module("services.member_backend")

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = REPO_ROOT / "jty-extensions" / "app"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"

#: 契约 K2 模板表头（逐字）
HEADER = "用户名,姓名,部门,角色,邮箱,手机号"
#: 契约 K2 预检响应的顶层键（逐字）
PREVIEW_KEYS = {"total", "passed", "failed", "confirm_token", "rows"}
#: 契约 K2 预检行的键（逐字）
PREVIEW_ROW_KEYS = {"line", "username", "display_name", "dept_name", "role", "verdict", "reason"}

_UTF8_BOM = b"\xef\xbb\xbf"
_DIGEST_HEX = re.compile(r"[0-9a-f]{64}")


# ---------------------------------------------------------------------------
# 夹具与工具
# ---------------------------------------------------------------------------
@pytest.fixture
def backend() -> Any:
    """带合成种子的内存 fake（每个用例独立实例，互不串扰）。"""
    return member_backend.InMemoryMemberBackend()


@pytest.fixture
def store() -> Any:
    """默认口径的预检缓存（真实时钟、真实随机源）。"""
    return member_import.PreviewTokenStore()


def load_fixture(name: str) -> bytes:
    """读取合成 CSV 夹具原始字节。"""
    return (FIXTURES_DIR / name).read_bytes()


def make_csv(*lines: str, newline: str = "\r\n") -> bytes:
    """按给定行与行尾拼出一份 CSV 字节（默认 CRLF，与 Excel 另存形态一致）。"""
    return (newline.join(lines) + newline).encode("utf-8")


def fresh_rows(count: int, prefix: str = "syn_fresh") -> list[str]:
    """生成 ``count`` 行必然合法的数据行（用户名互不相同且不与种子冲突）。"""
    return [f"{prefix}_{index},合成成员{index},路线一所,普通成员,," for index in range(count)]


def spy_backend(backend: Any) -> list[str]:
    """给 fake 的协议方法装上调用记录器，返回被调用方法名清单（就地改动该实例）。

    覆盖全部协议方法：读（``get_meta`` / ``username_exists``）与写
    （``create_member`` / ``create_members`` / ``update_member`` / ``set_status`` /
    ``reset_password`` / ``revoke_sessions``）。
    """
    calls: list[str] = []
    for name in (
        "get_meta",
        "username_exists",
        "create_member",
        "create_members",
        "update_member",
        "set_status",
        "reset_password",
        "revoke_sessions",
    ):
        original = getattr(backend, name)

        def wrapped(*args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            calls.append(_name)
            return _original(*args, **kwargs)

        setattr(backend, name, wrapped)
    return calls


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def test_template_has_utf8_bom_crlf_and_exact_header() -> None:
    """模板：UTF-8 带 BOM、CRLF 行尾、表头与契约 K2 逐字一致。"""
    raw = member_import.render_template_csv()
    assert raw.startswith(_UTF8_BOM)
    body = raw[len(_UTF8_BOM):].decode("utf-8")
    assert body == "用户名,姓名,部门,角色,邮箱,手机号\r\n"
    assert "\n" not in body.rstrip("\r\n")


def test_template_has_no_example_rows() -> None:
    """模板只含表头、不含示例行（避免示例被误导入）；再次解析得到「没有数据行」。"""
    assert member_import.TEMPLATE_HEADER == ("用户名", "姓名", "部门", "角色", "邮箱", "手机号")
    with pytest.raises(member_import.ImportFileError) as excinfo:
        member_import.parse_import_csv(member_import.render_template_csv())
    assert "没有成员数据行" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 解码与解析
# ---------------------------------------------------------------------------
def test_parse_strips_utf8_bom_from_uploaded_file(backend: Any) -> None:
    """带 BOM 的 UTF-8 文件：BOM 被剥离，中文内容完好，全部行通过。"""
    rows = member_import.parse_import_csv(load_fixture("synthetic_member_import_utf8_bom.csv"))
    assert [row.line for row in rows] == [2, 3, 4]
    assert rows[0].cells == (
        "syn_new_alpha", "合成新成员甲", "路线一所", "普通成员",
        "syn_new_alpha@synthetic.invalid", "13900000031",
    )
    batch = member_import.build_preview(
        load_fixture("synthetic_member_import_utf8_bom.csv"), backend, operator_id=1
    )
    assert (batch.total, batch.passed, batch.failed) == (3, 3, 0)


def gb18030_bytes() -> bytes:
    """由 UTF-8 合格夹具现场编码出真实的 GB18030 字节。

    刻意不在仓库里存放非 UTF-8 的夹具文件（会让 diff 快照成为混合编码），
    但解码回退路径仍然用真实的非 UTF-8 字节来验证。
    """
    return load_fixture("synthetic_member_import_ok.csv").decode("utf-8").encode("gb18030")


def test_parse_accepts_gb18030_fallback(backend: Any) -> None:
    """非 UTF-8（GB18030）文件：回退解码成功（中文 Windows 上 Excel 常见另存形态）。"""
    raw = gb18030_bytes()
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")  # 非空转：这串字节确实不是合法 UTF-8，回退路径被真实触发
    rows = member_import.parse_import_csv(raw)
    assert len(rows) == 3
    assert rows[1].cells[1] == "合成新成员乙"


def test_parse_accepts_crlf_and_counts_physical_lines() -> None:
    """CRLF 行尾：行号为物理行号（表头为第 1 行），空行不计入。"""
    raw = make_csv(HEADER, "syn_a,甲,路线一所,普通成员,,", "syn_b,乙,桥隧所,管理员,,")
    rows = member_import.parse_import_csv(raw)
    assert [(row.line, row.cells[0]) for row in rows] == [(2, "syn_a"), (3, "syn_b")]


def test_parse_skips_blank_lines_but_keeps_physical_line_numbers() -> None:
    """整行为空的行被跳过，但其后的行仍按物理行号标注。"""
    raw = make_csv(HEADER, "", "   ", "syn_a,甲,路线一所,普通成员,,", "", "syn_b,乙,桥隧所,只读成员,,")
    rows = member_import.parse_import_csv(raw)
    assert [(row.line, row.cells[0]) for row in rows] == [(4, "syn_a"), (6, "syn_b")]


def test_parse_rejects_wrong_header_with_plain_chinese() -> None:
    """表头与模板不一致 → 通俗中文拒绝，并提示下载最新模板。"""
    with pytest.raises(member_import.ImportFileError) as excinfo:
        member_import.parse_import_csv(load_fixture("synthetic_member_import_wrong_header.csv"))
    assert "表头与模板不一致" in str(excinfo.value)
    assert "用户名,姓名,部门,角色,邮箱,手机号" in str(excinfo.value)


@pytest.mark.parametrize(
    "raw, marker",
    [
        pytest.param(b"", "空的", id="空文件"),
        pytest.param(b"\n \n\r\n", "空的", id="仅空白行"),
        pytest.param(_UTF8_BOM, "空的", id="仅 BOM"),
        pytest.param("用户名,姓名,部门,角色,邮箱,手机号\n\n".encode("utf-8"), "没有成员数据行", id="仅表头"),
        pytest.param("用户名,姓名,部门,角色,邮箱,手机号\r\n".encode("utf-16"), "无法识别文件编码", id="UTF-16 文件"),
        pytest.param(b"\xff\xfe\x00" + bytes(range(256)), "无法识别文件编码", id="乱码字节"),
    ],
)
def test_parse_rejects_unusable_files_with_plain_chinese(raw: bytes, marker: str) -> None:
    """空文件 / 仅表头 / UTF-16 / 乱码：一律通俗中文拒绝（不抛裸异常、不回显字节）。"""
    with pytest.raises(member_import.ImportFileError) as excinfo:
        member_import.parse_import_csv(raw)
    assert marker in str(excinfo.value)


def test_parse_rejects_oversized_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """超过大小上限 → 拒绝；上限是模块级常量（调参入口），这里调小以验证分支真实可触发。"""
    monkeypatch.setattr(member_import, "MAX_UPLOAD_BYTES", 64)
    with pytest.raises(member_import.ImportFileError) as excinfo:
        member_import.parse_import_csv(make_csv(HEADER, *fresh_rows(6)))
    assert "导入文件过大" in str(excinfo.value)
    # 对照：同样内容在默认上限下可正常解析（证明拦截来自上限而非内容）
    monkeypatch.undo()
    assert len(member_import.parse_import_csv(make_csv(HEADER, *fresh_rows(6)))) == 6


def test_parse_rejects_too_many_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """行数超过单次上限 → 拒绝，提示拆分分批。"""
    assert member_import.MAX_IMPORT_ROWS == 1000  # 经验阈值的调参入口（见假设清单）
    monkeypatch.setattr(member_import, "MAX_IMPORT_ROWS", 3)
    with pytest.raises(member_import.ImportFileError) as excinfo:
        member_import.parse_import_csv(make_csv(HEADER, *fresh_rows(4)))
    assert "单次最多导入 3 行" in str(excinfo.value)
    assert len(member_import.parse_import_csv(make_csv(HEADER, *fresh_rows(3)))) == 3


# ---------------------------------------------------------------------------
# 逐行校验（原因 = 「第 N 行：通俗中文」）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "line, expected_phrase",
    [
        pytest.param("syn_a,无部门,,普通成员,,", "部门不能为空", id="部门为空"),
        pytest.param("syn_a,部门不存在,火星所,普通成员,,", "部门「火星所」不存在", id="部门不存在"),
        pytest.param("syn_a,角色为空,路线一所,,,", "角色不能为空", id="角色为空"),
        pytest.param("syn_a,角色不正确,路线一所,超管,,", "角色「超管」不正确", id="角色不正确"),
        pytest.param("syn_a,邮箱不正确,路线一所,只读成员,不是邮箱,", "邮箱格式不正确", id="邮箱不正确"),
        pytest.param("syn_a,手机号不正确,路线一所,ADMIN,,12345", "手机号格式不正确", id="手机号不正确"),
        pytest.param("syn_a,列数不足,路线一所", "列数与模板不一致（应为 6 列）", id="列数不足"),
        pytest.param("syn_a,列数过多,路线一所,普通成员,,,", "列数与模板不一致（应为 6 列）", id="列数过多"),
        pytest.param(",无用户名,路线一所,普通成员,,", "用户名不能为空", id="用户名为空"),
        pytest.param("bad name!,非法用户名,路线一所,普通成员,,", "用户名须以字母或数字开头", id="用户名非法"),
        pytest.param("x" * 31 + ",超长用户名,路线一所,普通成员,,", "用户名须以字母或数字开头", id="用户名超长"),
        pytest.param("syn_a,,路线一所,普通成员,,", "姓名不能为空", id="姓名为空"),
    ],
)
def test_row_failure_reason_is_line_numbered_plain_chinese(
    backend: Any, line: str, expected_phrase: str
) -> None:
    """单行不合格：判定未通过；原因 = 「第 N 行：」前缀 + 通俗中文关键短语。

    契约只逐字约束了行号前缀形态与一例文案；其余原因的具体措辞不受契约约束，
    故此处断言「前缀 + 关键短语包含」，不写死全文。
    """
    batch = member_import.build_preview(make_csv(HEADER, line), backend, operator_id=1)
    assert (batch.total, batch.passed, batch.failed) == (1, 0, 1)
    row = batch.rows[0]
    assert row.verdict == member_import.VERDICT_FAILED
    assert row.reason is not None and row.reason.startswith("第 2 行：")
    assert expected_phrase in row.reason
    assert not re.search(r"[A-Za-z]{4,}", row.reason.replace("ADMIN", ""))  # 通俗中文，不夹带英文术语


def test_validation_order_first_failing_field_wins(backend: Any) -> None:
    """校验顺序：用户名 → 姓名 → 部门 → 角色 → 邮箱 → 手机号。

    一行同时含六处错误，逐项修正后原因按顺序推进（证明顺序由实现保证，
    而不是「任取一处」）。措辞不受契约约束，断言关键短语。
    """
    cells = ["bad name!", "", "火星所", "超管", "不是邮箱", "12345"]
    expected_in_order = [
        "用户名须以字母或数字开头",
        "姓名不能为空",
        "部门「火星所」不存在",
        "角色「超管」不正确",
        "邮箱格式不正确",
        "手机号格式不正确",
    ]
    fixes = ["syn_order_ok", "顺序甲", "路线一所", "普通成员", "a@synthetic.invalid", "13900000001"]
    for index, expected in enumerate(expected_in_order):
        row = member_import.build_preview(
            make_csv(HEADER, ",".join(cells)), backend, operator_id=1
        ).rows[0]
        assert row.verdict == member_import.VERDICT_FAILED
        assert row.reason is not None and row.reason.startswith("第 2 行：")
        assert expected in row.reason
        cells[index] = fixes[index]
    # 六项全部修正后该行通过
    final = member_import.build_preview(make_csv(HEADER, ",".join(cells)), backend, operator_id=1)
    assert (final.passed, final.failed) == (1, 0)


@pytest.mark.parametrize(
    "text, expected_key",
    [
        pytest.param("普通成员", "member", id="中文名称"),
        pytest.param("管理员", "admin", id="管理员中文名称"),
        pytest.param("只读成员", "readonly", id="只读成员中文名称"),
        pytest.param("member", "member", id="角色键"),
        pytest.param(" ADMIN ", "admin", id="角色键忽略大小写与空白"),
        pytest.param("ReadOnly", "readonly", id="角色键混合大小写"),
    ],
)
def test_role_accepts_chinese_label_or_key(text: str, expected_key: str) -> None:
    """角色列可填中文名称或角色键（不区分大小写），统一规范化为角色键。"""
    assert member_backend.normalize_role(text) == expected_key


def test_phone_is_normalized_but_never_echoed_in_reason() -> None:
    """手机号容忍空格与连字符；非法号码的原因文案不回显原始号码。"""
    assert member_backend.normalize_phone("139 0000 0009") == "13900000009"
    assert member_backend.normalize_phone("139-0000-0009") == "13900000009"
    assert member_backend.normalize_phone("") is None
    assert member_backend.normalize_phone(None) is None
    bad = "13899999999"  # 合成号码，仅用于证明原因不回显
    with pytest.raises(member_backend.MemberFieldError) as excinfo:
        member_backend.normalize_phone(bad + "9")
    assert bad not in excinfo.value.reason
    assert excinfo.value.reason == "手机号格式不正确（应为 11 位数字）"


# ---------------------------------------------------------------------------
# 预检
# ---------------------------------------------------------------------------
def test_preview_reports_existing_username_with_k2_example_line_7(backend: Any) -> None:
    """契约 K2 示例逐字：第 7 行的用户名已存在 → ``第 7 行：用户名已存在``。"""
    raw = make_csv(
        HEADER,
        *fresh_rows(5),
        "synthetic_zhang,契约示例已存在,路线一所,普通成员,,",
    )
    batch = member_import.build_preview(raw, backend, operator_id=1)
    failed_rows = [row for row in batch.rows if row.verdict == member_import.VERDICT_FAILED]
    assert [row.reason for row in failed_rows] == ["第 7 行：用户名已存在"]
    assert (batch.total, batch.passed, batch.failed) == (6, 5, 1)


def test_preview_existing_username_check_ignores_case_and_includes_disabled(backend: Any) -> None:
    """查重忽略大小写；已停用成员同样算占用。"""
    assert backend.get_member(4).status == "disabled"  # 种子 synthetic_li 为停用状态
    raw = make_csv(HEADER, "SYNTHETIC_ZHANG,大小写,路线一所,普通成员,,", "SYNTHETIC_LI,停用占用,路线一所,普通成员,,")
    reasons = [row.reason for row in member_import.build_preview(raw, backend, operator_id=1).rows]
    assert reasons == ["第 2 行：用户名已存在", "第 3 行：用户名已存在"]


def test_preview_detects_in_file_duplicates_ignoring_case(backend: Any) -> None:
    """文件内重复：首次出现放行，其后同名行未通过并指出首见行号。"""
    raw = make_csv(HEADER, *fresh_rows(1), "syn_dup,重复甲,桥隧所,普通成员,,", "SYN_DUP,重复乙,桥隧所,普通成员,,")
    rows = member_import.build_preview(raw, backend, operator_id=1).rows
    assert [row.verdict for row in rows] == ["passed", "passed", "failed"]
    assert rows[2].reason == "第 4 行：文件内用户名重复（与第 3 行相同）"


def test_preview_mixed_fixture_verdicts() -> None:
    """混合夹具：15 行里恰 3 行通过（文件内重复的首见行按设计放行）；未通过行的原因与物理行号对应。"""
    backend = member_backend.InMemoryMemberBackend()
    batch = member_import.build_preview(
        load_fixture("synthetic_member_import_mixed.csv"), backend, operator_id=1
    )
    assert (batch.total, batch.passed, batch.failed) == (15, 3, 12)
    verdict_by_line = {row.line: row.verdict for row in batch.rows}
    assert verdict_by_line[13] == member_import.VERDICT_PASSED  # syn_dup_a：首见行放行
    passed = {row.username for row in batch.rows if row.verdict == member_import.VERDICT_PASSED}
    assert passed == {"syn_dup_a", "syn_good_b", "syn_good_c"}
    failed_by_line = {row.line: row.reason for row in batch.rows if row.verdict == member_import.VERDICT_FAILED}
    assert "用户名须以字母或数字开头" in failed_by_line[3]
    assert "部门「火星所」不存在" in failed_by_line[6]
    assert failed_by_line[12] == "第 12 行：用户名已存在"  # 契约 K2 逐字形态
    assert failed_by_line[14] == "第 14 行：文件内用户名重复（与第 13 行相同）"
    assert all(reason is not None and reason.startswith(f"第 {line} 行：") for line, reason in failed_by_line.items())


def test_preview_response_shape_matches_k2_exactly(backend: Any) -> None:
    """预检响应：顶层五键、行七键（逐字），**不含邮箱与手机号**。"""
    raw = make_csv(HEADER, "syn_shape,形态甲,路线一所,普通成员,syn_shape@synthetic.invalid,13900000041")
    batch = member_import.build_preview(raw, backend, operator_id=1)
    payload = batch.to_preview_json("synthetic-confirm-token")
    assert set(payload) == PREVIEW_KEYS
    assert set(payload["rows"][0]) == PREVIEW_ROW_KEYS
    assert payload["rows"][0] == {
        "line": 2,
        "username": "syn_shape",
        "display_name": "形态甲",
        "dept_name": "路线一所",
        "role": "member",
        "verdict": "passed",
        "reason": None,
    }
    serialized = repr(payload)
    assert "syn_shape@synthetic.invalid" not in serialized
    assert "13900000041" not in serialized


def test_preview_queries_existing_username_only_once(backend: Any) -> None:
    """同名（忽略大小写）在一个文件内只向后端查重一次。"""
    calls = spy_backend(backend)
    raw = make_csv(HEADER, "syn_once,查重甲,路线一所,普通成员,,", "SYN_ONCE,查重乙,桥隧所,普通成员,,")
    member_import.build_preview(raw, backend, operator_id=1)
    assert calls.count("username_exists") == 1


def test_preview_bad_department_meta_is_backend_rejection(backend: Any) -> None:
    """后端部门元数据形态不合约 → 按后端拒绝处理（MemberBackendRejected），不产生预检。"""
    backend.get_meta = lambda: {"roles": [], "departments": "not-a-list", "statuses": []}  # type: ignore[method-assign]
    with pytest.raises(member_backend.MemberBackendRejected):
        member_import.build_preview(make_csv(HEADER, *fresh_rows(1)), backend, operator_id=1)


def test_preview_writes_nothing(backend: Any, store: Any) -> None:
    """预检不写入任何数据：只调用只读方法，成员快照与口令摘要均不变。"""
    calls = spy_backend(backend)
    before = backend.snapshot()
    raw = make_csv(
        HEADER,
        *fresh_rows(2),
        "synthetic_zhang,已存在,路线一所,普通成员,,",
        "syn_dup,重复甲,桥隧所,普通成员,,",
        "syn_dup,重复乙,桥隧所,普通成员,,",
        "syn_bad,列数不足,路线一所",
    )
    batch = member_import.build_preview(raw, backend, operator_id=1)
    store.put(batch)
    assert set(calls) == {"get_meta", "username_exists"}
    assert backend.snapshot() == before
    assert backend.plaintext_passwords_in_memory([]) == []
    # 非空转：记录器确实能捕捉写方法（证明上面的断言不是恒真）
    backend.create_member(
        member_backend.NewMember("syn_probe", "探针", 2, "member"),
        password=member_backend.generate_initial_password(),
    )
    assert "create_member" in calls


def test_preview_token_comes_from_secrets_token_urlsafe_24(backend: Any) -> None:
    """契约 K2 ⑤ 逐字：令牌由 ``secrets.token_urlsafe(24)`` 生成（非空转：替换随机源即改变令牌）。"""
    batch = member_import.build_preview(make_csv(HEADER, *fresh_rows(1)), backend, operator_id=1)
    seen: list[int | None] = []
    real = secrets.token_urlsafe

    def fake_token_urlsafe(nbytes: int | None = None) -> str:
        seen.append(nbytes)
        return "synthetic-preview-token"

    secrets.token_urlsafe = fake_token_urlsafe  # type: ignore[assignment]
    try:
        token = member_import.PreviewTokenStore().put(batch)
    finally:
        secrets.token_urlsafe = real  # type: ignore[assignment]
    assert seen == [24]
    assert token == "synthetic-preview-token"
    assert len(member_import.PreviewTokenStore().put(batch)) == 32  # 真实随机源：24 字节 → 32 字符


# ---------------------------------------------------------------------------
# confirm_token 缓存：TTL 10 分钟、单次有效、绑定操作者
# ---------------------------------------------------------------------------
class _Clock:
    """可拨动的单调时钟（注入 PreviewTokenStore，使 TTL 判定可确定性测试）。"""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _ok_batch(backend: Any, *, operator_id: int = 7, rows: int = 2) -> Any:
    """一批全部通过的预检结果。"""
    return member_import.build_preview(make_csv(HEADER, *fresh_rows(rows)), backend, operator_id=operator_id)


def test_confirm_token_is_single_use(backend: Any) -> None:
    """confirm_token 单次有效：第二次取出为空。"""
    store = member_import.PreviewTokenStore()
    token = store.put(_ok_batch(backend))
    assert store.pop(token, 7) is not None
    assert store.pop(token, 7) is None
    assert len(store) == 0


def test_confirm_token_expires_exactly_at_ten_minutes(backend: Any) -> None:
    """TTL 恰为 10 分钟（契约 K2 ⑤）：第 599 秒仍有效，第 600 秒整即失效。"""
    assert member_import.CONFIRM_TOKEN_TTL_SECONDS == 600
    clock = _Clock()
    store = member_import.PreviewTokenStore(clock=clock)
    token = store.put(_ok_batch(backend))
    clock.advance(599)
    assert store.pop(token, 7) is not None
    token = store.put(_ok_batch(backend))
    clock.advance(600)
    assert store.pop(token, 7) is None
    assert len(store) == 0


def test_confirm_token_is_bound_to_operator(backend: Any) -> None:
    """令牌绑定操作者：他人不可消费，且不会烧毁原操作者的令牌。"""
    store = member_import.PreviewTokenStore()
    token = store.put(_ok_batch(backend, operator_id=7))
    assert store.pop(token, 8) is None
    assert store.pop(token, 7) is not None


def test_store_evicts_expired_first_then_oldest_when_full(backend: Any) -> None:
    """容量满：先清过期项；仍满则淘汰最旧一批（被淘汰的令牌随即失效）。"""
    clock = _Clock()
    store = member_import.PreviewTokenStore(max_pending=3, clock=clock)
    first = store.put(_ok_batch(backend))
    clock.advance(1)
    second = store.put(_ok_batch(backend))
    clock.advance(1)
    third = store.put(_ok_batch(backend))
    assert len(store) == 3
    clock.advance(600)  # 三者全部过期
    fourth = store.put(_ok_batch(backend))
    assert len(store) == 1
    assert store.pop(first, 7) is None
    assert store.pop(fourth, 7) is not None  # 取出 fourth 后缓存清空
    assert len(store) == 0
    # 缓存清空后依次放入四批（上限三批）：最旧的第五批被淘汰，其余有效
    fifth = store.put(_ok_batch(backend))
    clock.advance(1)
    sixth = store.put(_ok_batch(backend))
    clock.advance(1)
    seventh = store.put(_ok_batch(backend))
    clock.advance(1)
    eighth = store.put(_ok_batch(backend))
    assert len(store) == 3
    assert store.pop(fifth, 7) is None  # 最旧的一批已被淘汰
    assert store.pop(sixth, 7) is not None
    assert store.pop(seventh, 7) is not None
    assert store.pop(eighth, 7) is not None
    # second / third 两枚早已在过期清理中作废
    assert store.pop(second, 7) is None
    assert store.pop(third, 7) is None


@pytest.mark.parametrize("bad_token", ["", "x" * 129, None, 42, ["not-a-str"]])
def test_store_rejects_malformed_tokens(backend: Any, bad_token: Any) -> None:
    """畸形令牌一律返回空，不抛异常。"""
    store = member_import.PreviewTokenStore()
    store.put(_ok_batch(backend))
    assert store.pop(bad_token, 7) is None


def test_store_holds_only_token_digest_not_token(backend: Any) -> None:
    """缓存内只存令牌的 SHA-256 摘要：缓存状态里找不到令牌明文。"""
    store = member_import.PreviewTokenStore()
    token = store.put(_ok_batch(backend))
    state = repr(vars(store))
    assert "ImportBatch" in state  # 非空转：状态快照里确实有缓存条目
    assert token not in state


def test_store_rejects_non_positive_capacity() -> None:
    with pytest.raises(ValueError):
        member_import.PreviewTokenStore(max_pending=0)


# ---------------------------------------------------------------------------
# 确认导入（原子：任一行失败则整批不写入）
# ---------------------------------------------------------------------------
def test_import_atomic_when_username_taken_after_preview(backend: Any) -> None:
    """预检之后用户名被他人占用 → 整批不写入（同批其余成员也不创建）。"""
    batch = member_import.build_preview(make_csv(HEADER, *fresh_rows(2)), backend, operator_id=7)
    assert batch.failed == 0
    backend.create_member(
        member_backend.NewMember("syn_fresh_0", "被抢先注册", 2, "member"),
        password=member_backend.generate_initial_password(),
    )
    before = backend.snapshot()
    with pytest.raises(member_backend.MemberBackendConflict):
        member_import.commit_batch(batch, backend)
    assert backend.snapshot() == before
    assert backend.username_exists("syn_fresh_1") is False


def test_import_atomic_when_department_removed_after_preview(backend: Any) -> None:
    """预检之后部门被撤销 → 整批不写入。"""
    batch = member_import.build_preview(
        make_csv(HEADER, *fresh_rows(1), "syn_dept_gone,部门失效,桥隧所,普通成员,,"), backend, operator_id=7
    )
    assert batch.failed == 0
    backend.drop_department(3)  # 桥隧所被撤销
    before = backend.snapshot()
    with pytest.raises(member_backend.MemberBackendRejected):
        member_import.commit_batch(batch, backend)
    assert backend.snapshot() == before


def test_import_atomic_fake_rejects_whole_batch_on_single_conflict(backend: Any) -> None:
    """fake 的批量创建本身原子：一批里只要一枚冲突，整批一枚都不落库。"""
    before = backend.snapshot()
    generator = member_backend.generate_initial_password
    with pytest.raises(member_backend.MemberBackendConflict):
        backend.create_members(
            [
                member_backend.NewMember("syn_atomic_a", "原子甲", 2, "member"),
                member_backend.NewMember("synthetic_zhang", "冲突行", 2, "member"),
                member_backend.NewMember("syn_atomic_c", "原子丙", 2, "member"),
            ],
            passwords=[generator(), generator(), generator()],
        )
    assert backend.snapshot() == before
    # 对照：同一批去掉冲突行后可整批成功（证明失败确由冲突行引起）
    created = backend.create_members(
        [
            member_backend.NewMember("syn_atomic_a", "原子甲", 2, "member"),
            member_backend.NewMember("syn_atomic_c", "原子丙", 2, "member"),
        ],
        passwords=[generator(), generator()],
    )
    assert [record.username for record in created] == ["syn_atomic_a", "syn_atomic_c"]


def test_confirm_rejects_batch_with_failed_rows_without_touching_backend(backend: Any) -> None:
    """含未通过行的批次：确认导入被拒（E_IMPORT_HAS_FAILED_ROWS），且不触碰后端写方法。"""
    calls = spy_backend(backend)
    raw = make_csv(HEADER, *fresh_rows(1), "syn_bad,列数不足,路线一所")
    batch = member_import.build_preview(raw, backend, operator_id=7)
    before = backend.snapshot()
    with pytest.raises(member_import.ImportRejected) as excinfo:
        member_import.commit_batch(batch, backend)
    assert excinfo.value.code == member_import.E_IMPORT_HAS_FAILED_ROWS
    assert "未通过" in excinfo.value.message
    assert set(calls) == {"get_meta", "username_exists"}
    assert backend.snapshot() == before


def test_confirm_success_creates_members_and_counts() -> None:
    """干净批次确认导入：``{created, total}`` 与实际创建一致，成员均为启用状态。"""
    backend = member_backend.InMemoryMemberBackend()
    batch = member_import.build_preview(load_fixture("synthetic_member_import_ok.csv"), backend, operator_id=7)
    result = member_import.commit_batch(batch, backend)
    assert result.to_json() == {"created": 3, "total": 3}
    assert len(result.member_ids) == 3
    created = [backend.get_member(member_id) for member_id in result.member_ids]
    assert [record.username for record in created] == ["syn_new_alpha", "syn_new_beta", "syn_new_gamma"]
    assert [record.role for record in created] == ["member", "admin", "readonly"]
    assert all(record.status == "active" for record in created)


def test_imported_members_get_secrets_passwords_never_returned_or_kept(backend: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """导入成员各得一枚 secrets 口令；口令不进结果、不留明文。"""
    issued: list[str] = []

    def issuing_factory() -> str:
        password = member_backend.generate_initial_password()
        issued.append(password)
        return password

    batch = member_import.build_preview(make_csv(HEADER, *fresh_rows(2)), backend, operator_id=7)
    result = member_import.commit_batch(batch, backend, password_factory=issuing_factory)
    assert len(issued) == 2 and len(set(issued)) == 2
    assert set(result.to_json()) == {"created", "total"}
    assert all(password not in repr(result) for password in issued)
    assert backend.plaintext_passwords_in_memory(issued) == []
    # 非空转：把一枚明文塞进 fake 的内部状态后，检测器必须能报出来
    monkeypatch.setattr(backend, "_members", {"leaked": issued[0]})
    assert backend.plaintext_passwords_in_memory(issued) == [issued[0]]


def test_commit_detects_backend_count_mismatch(backend: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """后端返回的创建数量与提交数量不一致 → 按后端拒绝处理（不谎报成功）。"""
    batch = member_import.build_preview(make_csv(HEADER, *fresh_rows(2)), backend, operator_id=7)
    monkeypatch.setattr(backend, "create_members", lambda members, passwords: [])
    with pytest.raises(member_backend.MemberBackendRejected):
        member_import.commit_batch(batch, backend)


# ---------------------------------------------------------------------------
# 静态红线（镜像验收命令，使门禁同时成为用例）
# ---------------------------------------------------------------------------
_SEAM_SOURCES = (
    APP_DIR / "routers" / "admin_members.py",
    APP_DIR / "services" / "member_import.py",
    APP_DIR / "services" / "member_backend.py",
)
_RANDOM_PATTERN = re.compile(r"import random|random\.")


def test_sources_never_use_random_module() -> None:
    """CMD-B5 镜像：三个交付文件零 ``random`` 依赖（初始口令与令牌只用 secrets）。"""
    for path in _SEAM_SOURCES:
        assert not _RANDOM_PATTERN.search(path.read_text(encoding="utf-8")), path
    # 非空转：同一正则对禁用形态确实命中
    assert _RANDOM_PATTERN.search("import random\nrandom.choice([])\nsecrets.choice([])")


def test_backend_source_has_no_hardcoded_address_or_credential() -> None:
    """红线 7：后端 seam 源码零硬编码地址（无 http:// / https:// 字面量）。

    基座地址与服务令牌只从环境变量读取；环境变量名与占位键在源码中声明。
    """
    source = (APP_DIR / "services" / "member_backend.py").read_text(encoding="utf-8")
    assert "http://" not in source
    assert "https://" not in source
    assert member_backend.ENV_NAME_MEMBER_BACKEND_BASE_URL == "JTY_MEMBER_BACKEND_BASE_URL"
    assert member_backend.ENV_NAME_MEMBER_BACKEND_TOKEN == "JTY_MEMBER_BACKEND_TOKEN"


def test_dictionary_is_the_single_source_of_roles_statuses_and_departments() -> None:
    """契约 K2 ⑥：角色键与部门集中在唯一常量字典，派生视图与之一致。"""
    roles = member_backend.MEMBER_DICTIONARY["roles"]
    assert [(item["key"], item["label"]) for item in roles] == [
        ("member", "普通成员"),
        ("admin", "管理员"),
        ("readonly", "只读成员"),
    ]
    assert member_backend.ROLE_KEYS == tuple(item["key"] for item in roles)
    assert member_backend.ROLE_LABELS == {item["key"]: item["label"] for item in roles}
    assert [item["name"] for item in member_backend.MEMBER_DICTIONARY["departments"]] == [
        "院本部", "路线一所", "桥隧所", "造价所", "勘察二所", "信息中心",
    ]
    snapshot = member_backend.dictionary_snapshot()
    snapshot["roles"].append({"key": "tampered", "label": "篡改"})
    assert len(member_backend.MEMBER_DICTIONARY["roles"]) == 3  # 深拷贝：改动不回污染常量
