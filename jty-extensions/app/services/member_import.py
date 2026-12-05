# -*- coding: utf-8 -*-
"""services.member_import —— 成员批量导入的纯逻辑（Phase 1D · 分支 B · 契约 K2）。

导入三步（下载模板 → 上传预检 → 确认导入）中，本模块承担全部**与 HTTP 无关**
的确定性逻辑；路由层 ``routers.admin_members`` 只做鉴权、seam 注入、审计与
报文映射。

- 模板：UTF-8 BOM + 表头 ``用户名,姓名,部门,角色,邮箱,手机号``（契约 K2 逐字），
  **不含示例行**（避免示例被误导入）。
- 解析：剥离 UTF-8 BOM；UTF-8 严格解码，失败时回退 GB18030（中文 Windows 上
  Excel 另存的「CSV (逗号分隔)」常为 GBK 系编码）；表头必须与模板逐字一致。
- 逐行校验：列数 → 用户名 → 姓名 → 部门 → 角色 → 邮箱 → 手机号，首个不合格项
  即判该行未通过并给出**通俗中文原因**（「第 N 行：…」，N 为文件中的物理行号，
  表头为第 1 行）。
- 查重：文件内重复（忽略大小写）与系统中已存在（经 :meth:`MemberBackend.username_exists`）。
- 预检缓存：``confirm_token`` 用 ``secrets.token_urlsafe(24)`` 生成，服务端缓存
  TTL 10 分钟、**单次有效**、**绑定操作者**；缓存键只存令牌的 SHA-256 摘要。
- 确认导入：**原子**——整批经 :meth:`MemberBackend.create_members` 一次提交，
  该方法契约要求「任一行失败则整批不写入」。

硬性边界：

- **预检不写入任何数据**（只调用后端的只读方法 ``get_meta`` / ``username_exists``）；
- 导入成员的初始口令由 ``secrets`` 逐个生成且**不对外返回**（契约 K2 的导入响应
  只有 ``created`` / ``total``）；管理员如需发放口令，对成员逐个「重置密码」；
- 本模块零 ``random`` 依赖、零密钥、零真实数据。

进程口径：预检缓存位于**进程内存**，按计划书 §6 R4 的「单 worker」口径交付；
uvicorn 多 worker 共享需改用 Redis（部署期决定）。

红线对应：红线 6（写操作只经 seam，不直写数据库）、红线 7（零密钥 / 零真实数据）。
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping

try:  # 包内运行（uvicorn app.main:app）
    from .member_backend import (
        MemberBackend,
        MemberBackendRejected,
        MemberFieldError,
        NewMember,
        generate_initial_password,
        normalize_display_name,
        normalize_email,
        normalize_phone,
        normalize_role,
        normalize_username,
    )
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from services.member_backend import (
        MemberBackend,
        MemberBackendRejected,
        MemberFieldError,
        NewMember,
        generate_initial_password,
        normalize_display_name,
        normalize_email,
        normalize_phone,
        normalize_role,
        normalize_username,
    )

__all__ = [
    "CONFIRM_TOKEN_BYTES",
    "CONFIRM_TOKEN_TTL_SECONDS",
    "E_CONFIRM_TOKEN_INVALID",
    "E_IMPORT_HAS_FAILED_ROWS",
    "E_IMPORT_VALIDATION_FAILED",
    "ImportBatch",
    "ImportFileError",
    "ImportRejected",
    "ImportResult",
    "MAX_IMPORT_ROWS",
    "MAX_PENDING_PREVIEWS",
    "MAX_UPLOAD_BYTES",
    "PreviewRow",
    "PreviewTokenStore",
    "RawRow",
    "TEMPLATE_FILENAME",
    "TEMPLATE_HEADER",
    "build_preview",
    "commit_batch",
    "decode_import_csv",
    "parse_import_csv",
    "render_template_csv",
    "validate_row",
]

# ---------------------------------------------------------------------------
# 契约常量与经验阈值（经验阈值的调参入口即下列模块级常量，见假设清单）
# ---------------------------------------------------------------------------
#: 模板表头（契约 K2 逐字：用户名,姓名,部门,角色,邮箱,手机号）
TEMPLATE_HEADER: tuple[str, ...] = ("用户名", "姓名", "部门", "角色", "邮箱", "手机号")
#: 模板下载文件名（纯 ASCII，避免 Content-Disposition 编码问题）
TEMPLATE_FILENAME = "member_import_template.csv"
#: 单个导入文件的大小上限（经验阈值：1 MiB，回退路径为调大 / 调小本常量）
MAX_UPLOAD_BYTES = 1024 * 1024
#: 单次导入的数据行上限（经验阈值，回退路径同上）
MAX_IMPORT_ROWS = 1000
#: ``confirm_token`` 的随机字节数（契约 K2 ⑤ 逐字：``secrets.token_urlsafe(24)``）
CONFIRM_TOKEN_BYTES = 24
#: ``confirm_token`` 的有效期秒数（契约 K2 ⑤ 逐字：10 分钟）
CONFIRM_TOKEN_TTL_SECONDS = 600
#: 进程内同时挂起的预检上限（经验阈值；超限先清过期项，仍满则淘汰最旧一批）
MAX_PENDING_PREVIEWS = 256
#: 预检行判定的两个取值
VERDICT_PASSED = "passed"
VERDICT_FAILED = "failed"

#: 业务错误码（路由层映射为 HTTP 409 的 ``detail.code``）
E_CONFIRM_TOKEN_INVALID = "E_CONFIRM_TOKEN_INVALID"
E_IMPORT_HAS_FAILED_ROWS = "E_IMPORT_HAS_FAILED_ROWS"
E_IMPORT_VALIDATION_FAILED = "E_IMPORT_VALIDATION_FAILED"

_UTF8_BOM = b"\xef\xbb\xbf"
_MSG_FILE_EMPTY = "导入文件是空的，请先下载模板并填写成员信息后再上传"
_MSG_UNDECODABLE = "无法识别文件编码，请另存为「CSV UTF-8」格式后重新上传"
_MSG_UNPARSEABLE = "导入文件格式无法解析，请确认是逗号分隔的 CSV 文件"
_MSG_HEADER_MISMATCH = (
    "表头与模板不一致，请下载最新模板并在模板中填写"
    "（表头应为：用户名,姓名,部门,角色,邮箱,手机号）"
)
_MSG_NO_DATA_ROWS = "导入文件里没有成员数据行，请在模板表头下方逐行填写"


class ImportFileError(ValueError):
    """导入文件层面的错误（无法解码 / 表头不符 / 超限等）；消息即通俗中文提示。"""


class ImportRejected(Exception):
    """确认导入被拒绝；:attr:`code` 映射为 409 的 ``detail.code``。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def render_template_csv() -> bytes:
    """渲染导入模板：UTF-8 带 BOM、CRLF 行尾、仅一行表头（不含示例行）。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(TEMPLATE_HEADER)
    return buffer.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------------------
# 解码与解析
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RawRow:
    """解析出的一行原始数据（``line`` 为该行在文件中的物理行号）。"""

    line: int
    cells: tuple[str, ...]


def decode_import_csv(raw: bytes) -> str:
    """把上传的字节解码为文本；空文件 / 超限 / 无法解码一律抛 :class:`ImportFileError`。"""
    if len(raw) > MAX_UPLOAD_BYTES:
        # 提示里的上限在抛错时现取常量，保证调参后文案与实际一致
        raise ImportFileError(
            f"导入文件过大（上限 {MAX_UPLOAD_BYTES // 1024} KB），请拆分后分批导入"
        )
    if not raw or not raw.strip():
        raise ImportFileError(_MSG_FILE_EMPTY)
    body = raw[len(_UTF8_BOM):] if raw.startswith(_UTF8_BOM) else raw
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return body.decode("gb18030")
    except UnicodeDecodeError:
        raise ImportFileError(_MSG_UNDECODABLE) from None


def parse_import_csv(raw: bytes) -> list[RawRow]:
    """解析导入文件：校验表头并返回全部非空数据行（**不触碰任何后端**）。

    整行为空（所有单元格皆空白）的行直接跳过，不计入行数与总数。
    """
    text = decode_import_csv(raw)
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportFileError(_MSG_FILE_EMPTY) from None
    except csv.Error:
        raise ImportFileError(_MSG_UNPARSEABLE) from None
    if tuple(cell.strip() for cell in header) != TEMPLATE_HEADER:
        raise ImportFileError(_MSG_HEADER_MISMATCH)

    rows: list[RawRow] = []
    previous_line = reader.line_num
    try:
        for cells in reader:
            start_line = previous_line + 1
            previous_line = reader.line_num
            if not any(cell.strip() for cell in cells):
                continue
            rows.append(RawRow(line=start_line, cells=tuple(cells)))
            if len(rows) > MAX_IMPORT_ROWS:
                raise ImportFileError(
                    f"单次最多导入 {MAX_IMPORT_ROWS} 行，请拆分后分批导入"
                )
    except csv.Error:
        raise ImportFileError(_MSG_UNPARSEABLE) from None
    if not rows:
        raise ImportFileError(_MSG_NO_DATA_ROWS)
    return rows


# ---------------------------------------------------------------------------
# 逐行校验与预检构建
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PreviewRow:
    """预检结果中的一行（契约 K2：``line / username / display_name / dept_name /
    role / verdict / reason`` 七键，**不含邮箱与手机号**）。

    ``reason`` 为自带行号的通俗中文（如 ``第 7 行：用户名已存在``）；通过的行为 ``None``。
    ``role`` 在可识别时为角色键（``member`` / ``admin`` / ``readonly``），
    不可识别时保留原始填写内容，便于管理员对照修改。
    """

    line: int
    username: str
    display_name: str
    dept_name: str
    role: str
    verdict: str
    reason: str | None

    def to_json(self) -> dict[str, Any]:
        """转为契约 K2 的响应形态（键序即契约书序）。"""
        return {
            "line": self.line,
            "username": self.username,
            "display_name": self.display_name,
            "dept_name": self.dept_name,
            "role": self.role,
            "verdict": self.verdict,
            "reason": self.reason,
        }


def _cell(cells: tuple[str, ...], index: int) -> str:
    """取第 ``index`` 列并去除首尾空白；越界时返回空串。"""
    return cells[index].strip() if index < len(cells) else ""


def validate_row(
    row: RawRow, *, departments_by_name: Mapping[str, int]
) -> tuple[NewMember | None, PreviewRow]:
    """校验一行数据：返回 ``(成员资料 | None, 预检行)``。

    校验顺序：列数 → 用户名 → 姓名 → 部门 → 角色 → 邮箱 → 手机号；
    首个不合格项即判定该行未通过并给出通俗中文原因（带行号）。
    查重（文件内 / 系统中）不在此处，由 :func:`build_preview` 统一处理。
    """
    username_text = _cell(row.cells, 0)
    display_text = _cell(row.cells, 1)
    dept_text = _cell(row.cells, 2)
    role_text = _cell(row.cells, 3)

    def failed(reason: str) -> tuple[None, PreviewRow]:
        preview_row = PreviewRow(
            line=row.line,
            username=username_text,
            display_name=display_text,
            dept_name=dept_text,
            role=role_text,
            verdict=VERDICT_FAILED,
            reason=f"第 {row.line} 行：{reason}",
        )
        return None, preview_row

    if len(row.cells) != len(TEMPLATE_HEADER):
        return failed(f"列数与模板不一致（应为 {len(TEMPLATE_HEADER)} 列）")
    try:
        username = normalize_username(username_text)
        display_name = normalize_display_name(display_text)
    except MemberFieldError as exc:
        return failed(exc.reason)

    # 部门按名称精确匹配部门元数据（空或不存在均为未通过）
    if not dept_text:
        return failed("部门不能为空")
    dept_id = departments_by_name.get(dept_text)
    if dept_id is None:
        return failed(f"部门「{dept_text[:20]}」不存在，请填写部门列表中的名称")

    try:
        role = normalize_role(role_text)
        email = normalize_email(_cell(row.cells, 4))
        phone = normalize_phone(_cell(row.cells, 5))
    except MemberFieldError as exc:
        return failed(exc.reason)

    member = NewMember(
        username=username,
        display_name=display_name,
        dept_id=int(dept_id),
        role=role,
        email=email,
        phone=phone,
    )
    preview_row = PreviewRow(
        line=row.line,
        username=username,
        display_name=display_name,
        dept_name=dept_text,
        role=role,
        verdict=VERDICT_PASSED,
        reason=None,
    )
    return member, preview_row


def _department_index(meta: Mapping[str, Any]) -> dict[str, int]:
    """把后端返回的部门元数据压成 ``{名称: id}``；形态不合约按后端拒绝处理。"""
    departments = meta.get("departments") if isinstance(meta, Mapping) else None
    if not isinstance(departments, list):
        raise MemberBackendRejected("部门元数据形态不合约")
    index: dict[str, int] = {}
    for item in departments:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            raise MemberBackendRejected("部门元数据形态不合约")
        dept_id = item.get("id")
        if not isinstance(dept_id, int) or isinstance(dept_id, bool):
            raise MemberBackendRejected("部门元数据形态不合约")
        index[item["name"]] = dept_id
    return index


@dataclass(frozen=True)
class ImportBatch:
    """一次预检的完整结果（缓存在服务端，待确认导入时取出）。"""

    operator_id: int
    rows: tuple[PreviewRow, ...]
    #: 仅通过校验的行（确认导入时提交的就是它们）
    members: tuple[NewMember, ...]
    total: int
    failed: int

    @property
    def passed(self) -> int:
        return len(self.members)

    def to_preview_json(self, confirm_token: str) -> dict[str, Any]:
        """契约 K2 预检响应：``{total, passed, failed, confirm_token, rows}``。"""
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "confirm_token": confirm_token,
            "rows": [row.to_json() for row in self.rows],
        }


def build_preview(raw: bytes, backend: MemberBackend, *, operator_id: int) -> ImportBatch:
    """预检：解析并逐行校验 + 查重，**不写入任何数据**。

    只调用后端的只读方法 ``get_meta``（取部门）与 ``username_exists``（查重，
    同名只查一次）。即使存在未通过行也返回完整批次——是否放行确认导入由
    :func:`commit_batch` 判定。
    """
    rows = parse_import_csv(raw)
    departments_by_name = _department_index(backend.get_meta())
    first_seen_in_file: dict[str, int] = {}
    exists_cache: dict[str, bool] = {}
    preview_rows: list[PreviewRow] = []
    passed_members: list[NewMember] = []
    for row in rows:
        member, preview_row = validate_row(row, departments_by_name=departments_by_name)
        if member is None:
            preview_rows.append(preview_row)
            continue
        folded = member.username.casefold()
        if folded in first_seen_in_file:
            preview_rows.append(
                dataclasses.replace(
                    preview_row,
                    verdict=VERDICT_FAILED,
                    reason=f"第 {row.line} 行：文件内用户名重复（与第 {first_seen_in_file[folded]} 行相同）",
                )
            )
            continue
        first_seen_in_file[folded] = row.line
        if folded not in exists_cache:
            exists_cache[folded] = bool(backend.username_exists(member.username))
        if exists_cache[folded]:
            preview_rows.append(
                dataclasses.replace(
                    preview_row,
                    verdict=VERDICT_FAILED,
                    reason=f"第 {row.line} 行：用户名已存在",
                )
            )
            continue
        passed_members.append(member)
        preview_rows.append(preview_row)
    return ImportBatch(
        operator_id=operator_id,
        rows=tuple(preview_rows),
        members=tuple(passed_members),
        total=len(preview_rows),
        failed=len(preview_rows) - len(passed_members),
    )


# ---------------------------------------------------------------------------
# 预检缓存（confirm_token：TTL 10 分钟、单次有效、绑定操作者）
# ---------------------------------------------------------------------------
def _new_confirm_token() -> str:
    """生成预检令牌（契约 K2 ⑤ 逐字：``secrets.token_urlsafe(24)``）。"""
    return secrets.token_urlsafe(CONFIRM_TOKEN_BYTES)


def _token_key(token: str) -> str:
    """缓存键：只存令牌的 SHA-256 摘要，内存中不落令牌明文。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _PendingPreview:
    """缓存条目：预检批次 + 登记时刻（单调时钟，由 :class:`PreviewTokenStore` 打点）。"""

    batch: ImportBatch
    stored_at: float


class PreviewTokenStore:
    """进程内预检缓存（单 worker 口径，计划书 §6 R4）。

    TTL 的时间口径**只属于本缓存**：批次在 ``put`` 时由缓存的时钟打点
    （``clock`` 可注入，便于确定性测试），到点即过期（``now - stored_at >= ttl``）。

    - ``put``：登记一批预检并返回 ``confirm_token``；先清过期项，仍满则淘汰最旧；
    - ``pop``：按令牌 + 操作者取出批次并**立即删除**（单次有效）。过期、未知、
      非本人预检一律返回 ``None``；非本人预检**不烧毁**原令牌（避免管理员之间
      互相使对方的预检失效）。
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = CONFIRM_TOKEN_TTL_SECONDS,
        max_pending: int = MAX_PENDING_PREVIEWS,
        clock: Callable[[], float] = time.monotonic,
        token_factory: Callable[[], str] = _new_confirm_token,
    ) -> None:
        if max_pending < 1:
            raise ValueError("max_pending 须不小于 1")
        self._lock = threading.RLock()
        self._ttl_seconds = ttl_seconds
        self._max_pending = max_pending
        self._clock = clock
        self._token_factory = token_factory
        self._entries: dict[str, _PendingPreview] = {}

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _is_expired(self, entry: _PendingPreview, now: float) -> bool:
        return now - entry.stored_at >= self._ttl_seconds

    def _purge_expired(self) -> None:
        now = self._clock()
        expired = [key for key, entry in self._entries.items() if self._is_expired(entry, now)]
        for key in expired:
            del self._entries[key]

    def put(self, batch: ImportBatch) -> str:
        """登记一批预检，返回 ``confirm_token``。"""
        with self._lock:
            self._purge_expired()
            while len(self._entries) >= self._max_pending:
                oldest = min(
                    self._entries, key=lambda key: self._entries[key].stored_at
                )
                del self._entries[oldest]
            for _ in range(8):  # 令牌碰撞（概率可忽略）时有限次重试
                token = self._token_factory()
                key = _token_key(token)
                if key not in self._entries:
                    self._entries[key] = _PendingPreview(
                        batch=batch, stored_at=self._clock()
                    )
                    return token
            raise RuntimeError("无法生成不重复的预检令牌")

    def pop(self, token: str, operator_id: int) -> ImportBatch | None:
        """取出并作废本人的预检批次；无效、过期或非本人一律 ``None``。"""
        if not isinstance(token, str) or not token or len(token) > 128:
            return None
        key = _token_key(token)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self._is_expired(entry, self._clock()):
                del self._entries[key]
                return None
            if entry.batch.operator_id != operator_id:
                return None
            del self._entries[key]
            return entry.batch


# ---------------------------------------------------------------------------
# 确认导入（原子）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ImportResult:
    """确认导入的结果。``member_ids`` 供路由层逐成员落审计，不进入响应。"""

    created: int
    total: int
    member_ids: tuple[int, ...]

    def to_json(self) -> dict[str, Any]:
        """契约 K2 确认导入响应：``{created, total}``。"""
        return {"created": self.created, "total": self.total}


def commit_batch(
    batch: ImportBatch,
    backend: MemberBackend,
    *,
    password_factory: Callable[[], str] = generate_initial_password,
) -> ImportResult:
    """确认导入：整批经 :meth:`MemberBackend.create_members` **一次**提交。

    - 批次含未通过行 → :class:`ImportRejected`（``E_IMPORT_HAS_FAILED_ROWS``），
      不触碰后端；
    - 后端在提交时重新校验（预检之后用户名可能被占用、部门可能被撤销），失败
      抛 :class:`~services.member_backend.MemberBackendError`，且依协议契约
      **整批不写入**；
    - 每个导入成员的初始口令由 ``password_factory``（缺省 ``secrets``）逐个生成，
      **不返回、不记录**。
    """
    if batch.failed:
        raise ImportRejected(E_IMPORT_HAS_FAILED_ROWS, "存在未通过的行，请修正后重新上传预检")
    if not batch.members:
        raise ImportRejected(E_IMPORT_HAS_FAILED_ROWS, "没有可导入的成员行")
    passwords = [password_factory() for _ in batch.members]
    created = backend.create_members(list(batch.members), passwords=passwords)
    if len(created) != len(batch.members):
        raise MemberBackendRejected("基座返回的创建数量与提交数量不一致")
    return ImportResult(
        created=len(created),
        total=batch.total,
        member_ids=tuple(int(record.id) for record in created),
    )
