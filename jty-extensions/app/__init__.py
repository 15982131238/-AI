# -*- coding: utf-8 -*-
"""jty-extensions —— 自研 FastAPI 扩展服务包（四川省交通勘察设计研究院 · 智汇交通 AI 平台）。

Phase 1A 交付内容：jty-model-proxy（CLAUDE.md 第 2 节红线 8：蜀道云控 DeepSeek Flash
模型接入代理），包含参数自动剔除、双 Profile 转发、Token 用量异步落账。

模块组织（均可通过 ``sys.path.insert(0, 'jty-extensions/app')`` 平铺导入）：
- ``main``：FastAPI 应用入口（import 即 Fail-Closed 配置校验，缺关键环境变量直接失败）；
- ``jty_model_proxy``：核心逻辑（UNSUPPORTED_PARAMS 剔除纯函数 / 双 Profile / 上游客户端 / 配置加载）；
- ``jty_usage_log``：Token 用量落账（UsageLogSink 协议 / InMemorySink / 异步封装）。

运行方式（在 ``jty-extensions/`` 目录下执行）::

    uvicorn app.main:app --host 127.0.0.1 --port 8000

单元测试：``pytest tests/test_jty_model_proxy.py -q``（httpx.MockTransport 本地模拟，绝不触网）。
"""
