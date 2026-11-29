# -*- coding: utf-8 -*-
"""jty-extensions 鉴权与核心域包（Phase 1C · 分支 A）。

本包承载身份认证 / 应用级 RBAC 模块：

- :mod:`auth`：BISHENG 同源 JWT 验签 + 角色校验（红线 7、裁决 J6：
  ``BISHENG_JWT_SECRET`` **请求时** Fail-Closed 惰性读取，绝不 import 期强制）。

导入约定与 ``app/main.py`` 双导入模式一致：
- 包内运行（``uvicorn app.main:app``）：``from .core.auth import require_roles``；
- 平铺运行（``sys.path.insert(0, 'jty-extensions/app')``）：
  ``from core.auth import require_roles``。

红线对应：红线 7（仓库安全）——本包不含任何密钥；密钥只从环境变量注入。
"""

from __future__ import annotations

__all__ = ["auth"]
