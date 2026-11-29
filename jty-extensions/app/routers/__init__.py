# -*- coding: utf-8 -*-
"""jty-extensions 路由装配层（Phase 1B · 分支 D）。

本包只做**薄挂载**：把 Phase 1B 已闭环的能力模块以固定前缀暴露到主仓
FastAPI 应用上，不含任何业务逻辑、不持有密钥、不回显上游地址。

跨分支契约（批次 20261129-1230-phase1b 的 00_plan.md §3 C8）：
- ``routers.pdf_pipeline.router``：``APIRouter``，prefix 恰为 ``/api/v1/kb/pdf``；
- ``routers.kb_sync.router``：``APIRouter``，prefix 恰为 ``/api/v1/kb/sse``。

导入约定（与 ``app/main.py`` 的双导入模式一致）：
- 包内运行（``uvicorn app.main:app``）：``from .pdf_pipeline import router``；
- 平铺运行（``sys.path.insert(0, 'jty-extensions/app')``）：``from routers.pdf_pipeline import router``。

红线对应：
- 红线 5（知识库）：SSE 实时同步 + 红框溯源数据口径在下游模块实现，本层只转发；
- 红线 7（仓库安全）：本层不含任何密钥 / 内网地址 / 真实工程数据；
- 红线 7（Fail-Closed）：非法入参一律 400，绝不静默降级。
"""

from __future__ import annotations

__all__ = ["kb_sync", "pdf_pipeline"]
