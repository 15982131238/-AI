/*
 * 顶栏（ui-spec §4-A）：高 56px 深海蓝，左侧返回工作台、居中标题、
 * 右侧口径版本徽章。口径版本与后端语义口径文件 version 契约锁定
 * （jty-extensions/config/semantic_catalog.yaml，import 期校验恰为 2026.11），
 * 升版时两端同步修改。
 */

/** 口径版本徽章文案（与 semantic_catalog.yaml version 契约锁定，升版须两端同步）。 */
export const CATALOG_VERSION_LABEL = '口径版本：2026.11';

interface TopBarProps {
  title: string;
}

export default function TopBar({ title }: TopBarProps) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between bg-nav-deep px-5">
      <div className="flex items-center gap-4">
        <a href="/" className="text-sm text-white hover:underline">
          ← 返回工作台
        </a>
        <h1 className="text-base font-semibold text-white">{title}</h1>
      </div>
      <span className="rounded-card border border-white bg-white px-2 py-1 text-[13px] text-nav-deep">
        {CATALOG_VERSION_LABEL}
      </span>
    </header>
  );
}
