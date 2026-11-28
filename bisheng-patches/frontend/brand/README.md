# brand/ —— 交勘院品牌资产与替换路径说明（Phase 1A / ui-spec §1 品牌规范）

本目录交付品牌占位 SVG 与双前端替换路径清单。真实院徽位图（PNG/SVG 源文件）
由院方提供后，按下表路径替换即可完成品牌落地，无需改动补丁结构。

## 品牌规范（ui-spec §1）

- 产品名：**智汇交通 AI 平台**
- 全称：**四川省交通勘察设计研究院 · 智汇交通 AI 平台**
- 色板：仅允许 ui-spec §1 色板（logo_jty.svg 内使用的 `#0D3B8E` / `#155EEF` /
  `#475569` 均在板内）。

## 交付物

| 文件 | 说明 |
|---|---|
| `logo_jty.svg` | 文字占位品牌图（桥梁拱圈极简图形 + 中文品牌名），真实院徽到位后整文件替换 |

## 替换目标路径（双前端，均为 v3.0.2 上游相对路径）

| # | 目标 | 上游路径 | 替换说明 |
|---|---|---|---|
| 1 | client favicon | `src/frontend/client/public/favicon.ico` | 用院徽生成多尺寸 ico 覆盖；或改 `index.html` 的 `<link rel="icon">` 指向本目录 SVG 转出的 PNG |
| 2 | platform favicon | `src/frontend/platform/public/favicon.ico` | 同上（双前端各自独立 public/） |
| 3 | 品牌 SVG（侧栏/登录页） | `src/frontend/client/public/`（新增 `logo_jty.svg`） | 运行时侧栏 LOGO 优先走后台配置：管理员在系统配置上传侧栏图标（`bsConfig.sidebarIcon.image`）与 `homeMenuDisplayName`，见 `WorkbenchSidebar.tsx` L69-70；静态落盘则把本 SVG 复制进 public/ 并在品牌组件引用 |
| 4 | HTML `<title>`（client） | `src/frontend/client/index.html` | `<title>` 改为「智汇交通 AI 平台」（可含全称） |
| 5 | HTML `<title>`（platform） | `src/frontend/platform/index.html` | 同上 |
| 6 | 侧栏品牌名兜底 | `src/frontend/client/src/layouts/WorkbenchSidebar/WorkbenchSidebar.tsx` L19 | `DEFAULT_BRAND_NAME = 'BISHENG'` → `'智汇交通 AI 平台'`（仅后台未配置显示名时的兜底；优先走后台配置项，不改源码） |

## 主题样式引入方式

`bisheng-patches/frontend/client/jty-theme.css` 为 client 端蓝白主题覆写，
二选一落地：

1. **构建期**：在 client 入口（`src/frontend/client/src/main.jsx`）最后
   `import './jty-theme.css'`（随 patches 一并 git apply 到源码树）；
2. **部署期**：Nginx 以 sub_filter / 额外 `<link>` 静态注入，源码树零改动。

推荐方式 1（构建期），与 `sidebar_trim.patch` 同批 git apply，验收链路一致。

## 验收对照（ui-spec §6 第 7 条）

换肤后 LOGO / favicon / 标题须为「四川省交通勘察设计研究院 · 智汇交通 AI 平台」；
真实院徽位图到位前，以本占位 SVG + `<title>` 文案先行满足品牌命名验收。
