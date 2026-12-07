/*
 * 顶栏（ui-spec §4-C）：深海蓝 56px，返回工作台 + 页面标题 + 管理员标识。
 */
export default function TopBar() {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between bg-nav-deep px-5">
      <div className="flex items-center gap-6">
        <a href="/" className="text-sm text-bg-canvas hover:underline">
          ← 返回工作台
        </a>
        <h1 className="text-lg text-bg-canvas">成员管理</h1>
      </div>
      <span className="rounded-card border border-bg-canvas px-3 py-1 text-sm text-bg-canvas">管理员</span>
    </header>
  );
}
