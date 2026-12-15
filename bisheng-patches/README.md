# bisheng-patches —— 上游基座微调补丁说明（批次 20261207-2103-launch-blockers · 分支 A）

> 红线 1（CLAUDE.md 第 2 节）：基座锁定 **BISHENG v3.0.2**（commit `81071da` 前缀，
> 全值 `81071da7ec5a30c1528a111db12bcf175af84471`）；不魔改上游核心代码，全部微调收敛本目录，
> `git apply --check` 验证通过方可合入。

## 1. 补丁清单

| # | 补丁文件 | 目标文件（基座内相对路径） | 容器内路径 | 作用 |
|---|---|---|---|---|
| 1 | `backend/cve_2026_111363_file_bbox_idor.patch` | `src/backend/bisheng/knowledge/domain/services/knowledge_service.py`<br>`src/backend/bisheng/citation/domain/services/citation_resolve_service.py` | `/app/bisheng/knowledge/domain/services/knowledge_service.py`<br>`/app/bisheng/citation/domain/services/citation_resolve_service.py` | **CVE-2026-111363（file_bbox 越权读取 IDOR）修复**：`KnowledgeService.get_file_bbox` 增加 Fail-Closed 鉴权（`login_user=None` 一律拒绝；先 `KnowledgeFileDao.query_by_id_sync` 确认文件存在，再 `require_business_action(action="download")` 校验，与上游 `get_file_share_with_auth` 同款惯例）；原取数函数体原样迁入新增的 `get_file_bbox_unchecked`（仅供服务端内部已完成可见性过滤的调用方使用，当前唯一调用方为引用溯源富化，严禁被任何 HTTP 端点直接调用）；内部调用方 `citation_resolve_service._resolve_bbox` 改调 `get_file_bbox_unchecked`（该调用方已在 `_enrich_rag_item` 完成可见性过滤），全树不再有 `get_file_bbox, None, None` 越权调用形态 |
| 2 | `backend/disable_web_skills.patch` | `src/backend/bisheng/main.py` | `/app/bisheng/main.py` | **Web 端技能执行面封堵**（红线 3 三层封堵之第③层）：`JTY_DISABLE_WEB_BUILTIN_SKILLS` 默认 `true` → 启动期跳过内置技能播种与技能包回填（Fail-Closed，显式设 `false` 才恢复上游默认行为） |

容器内路径依据（复验于基座 v3.0.2 = `81071da`）：
`src/backend/Dockerfile:3` `WORKDIR /app` + `src/backend/Dockerfile:13` `COPY ./ ./`（构建上下文为
`src/backend/`，故 `src/backend/bisheng/` 整包落至 `/app/bisheng/`）；
`docker/bisheng/entrypoint.sh:3` `export PYTHONPATH="./"`（即 `/app`）。

本目录其余文件（`backend/config.jty.template.yaml`、`backend/jty_skill_bootstrap.py`、`frontend/`）
不是 `*.patch`，不参与补丁门禁工具的遍历。

## 2. 部署步骤（顺序强制，不得跳步）

前置：部署机已装 Python ≥ 3.11（工具为纯标准库）与 git；`scripts/bisheng_patches.py` 与
`scripts/assert_bisheng_cve.py` 随仓库同版本部署。

```bash
# ① 获取基座并锁定 v3.0.2（commit 必须以 81071da 开头）
git clone -b v3.0.2 --depth 1 https://github.com/dataelement/bisheng.git bisheng
git -C bisheng rev-parse HEAD        # 必须 = 81071da7ec5a30c1528a111db12bcf175af84471

# ② 补丁门禁 check（只读：可应用性 + CRLF/UTF-8 补丁卫生；退出码 0 才继续）
python scripts/bisheng_patches.py check --clone bisheng

# ③ 真实打补丁（幂等；HEAD 前缀不符自动拒绝，默认按 81071da 前缀校验；退出码 0 才继续。
#    部署不传 --expect-rev，用工具默认值即可；显式传参仅供测试场景使用）
python scripts/bisheng_patches.py apply --clone bisheng

# ④ 补丁态核验（系统临时目录副本，clone 只读；必须 PATCHES=2 / CVE_PASS=3/3 / RESULT: PASS）
python scripts/bisheng_patches.py verify --clone bisheng

# ⑤ 全部通过后才启动/更新服务
docker compose -f deploy/docker-compose.jty.yml up -d
```

工具退出码约定：`0` = 通过；`1` = 门禁失败（补丁冲突 / 卫生不合格 / HEAD 前缀不符 /
CVE 核验未过 / 全树不变量被破坏）；`3` = 参数错误。任何非 0 都必须停线排查，**严禁绕过门禁**。

## 3. 部署期实测清单（上线验收必做，逐项留档）

1. **容器内补丁落地计数**（≥ 1 才算落地）：

   ```bash
   docker compose -f deploy/docker-compose.jty.yml exec bisheng-backend \
     grep -c "CVE-2026-111363" /app/bisheng/knowledge/domain/services/knowledge_service.py
   # 期望输出 ≥ 1；为 0 说明补丁未进容器镜像，立即停线
   ```

2. **双账号越权实测**（CVE-2026-111363 行为级验证；以下 `<...>` 全部为占位符，不含任何真实地址）：

   - 账号 A（文档属主）登录获取占位令牌并上传一份测试文档；
   - 账号 B（非属主）登录获取占位令牌，尝试读取 A 文档的 bbox —— **必须被拒**（HTTP 403，
     `UnAuthorizedError`）；
   - 账号 A 自取同一文档 bbox —— **必须成功**（HTTP 200）。

   ```bash
   # 账号 B 取他人文档 bbox：期望 403（<B_TOKEN>/<API_HOST>/<FILE_ID_A> 均为占位符）
   curl -s -o /dev/null -w "%{http_code}\n" \
     -H "Authorization: Bearer <B_TOKEN>" \
     "<API_HOST>/api/v1/knowledge/file_bbox?file_id=<FILE_ID_A>"
   # 期望输出: 403

   # 账号 A 自取：期望 200（<A_TOKEN> 为占位符）
   curl -s -o /dev/null -w "%{http_code}\n" \
     -H "Authorization: Bearer <A_TOKEN>" \
     "<API_HOST>/api/v1/knowledge/file_bbox?file_id=<FILE_ID_A>"
   # 期望输出: 200
   ```

3. **三 CVE 终态确认**（红线 1：上线前 100% 阻断）：

   ```bash
   python scripts/assert_bisheng_cve.py --source-dir bisheng/src/backend/bisheng
   # 期望退出码 0，输出「结论: 3/3 项有防护证据」
   ```

## 4. 日常维护约定

- 新增补丁一律落 `backend/*.patch`（纯 LF、UTF-8，禁 CRLF——门禁工具按字节计 CR 直接拒绝）；
- 补丁必须能在**未改动**的 `81071da` 基座上 `git apply --check` 通过（正向），或已应用态通过
  `--check --reverse`（幂等）；
- CI（`.github/workflows/ci-base-patch.yml`）在每次 push / PR 自动执行 check → verify（3/3）
  → 行为级测试，红了不合流；
- 相关测试：`tests/test_bisheng_patches.py`（工具闭环，全合成）、
  `tests/test_cve111363_patch_behavior.py`（T1~T8 行为级）、`tests/test_bisheng_cve_assert.py`
  （核验脚本自身，禁改）。
