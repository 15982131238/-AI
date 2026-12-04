# -*- coding: utf-8 -*-
"""jty-extensions 服务层包（Phase 1C · 分支 A）。

本包承载无路由依赖的确定性服务模块：

- :mod:`sql_security_gate`：sqlglot AST 安全门禁（红线 6，契约 K1）。

导入约定与 ``app/main.py`` 双导入模式一致：
- 包内运行（``uvicorn app.main:app``）：``from .services.sql_security_gate import ...``；
- 平铺运行（``sys.path.insert(0, 'jty-extensions/app')``）：
  ``from services.sql_security_gate import ...``。

红线对应：红线 6（问数与审计）——语义口径 + AST 门禁均在本包落地。
"""

from __future__ import annotations

__all__ = ["sql_security_gate"]
