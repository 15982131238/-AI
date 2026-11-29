import { useMemo, useState } from 'react';
import type { Citation, KbAsset, KbDrawerTab, SkillSummary } from '../lib/types';
import type { UserRole } from '../lib/role';
import { tokens } from '../theme/tokens';
import BboxOverlay from './BboxOverlay';
import QuoteList from './QuoteList';
import SkillRunPanel from './SkillRunPanel';

/**
 * src/components/KbDrawer.tsx
 *
 * 右侧「团队知识库 / PDF 溯源 / 企业技能」三页签抽屉（ui-spec：宽 360px，底色 #F4F7FC）。
 * 蓝白色板：深海蓝标题条 + 纯白卡片 + 冰蓝辅助底 + 边框灰描边；
 * 红框/报错 #D93025 与同步绿点 #1E8E3E 仅克制使用。
 */

export interface KbDrawerProps {
  open: boolean;
  onClose: () => void;
  role: UserRole;
  assets: KbAsset[];
  citations: Citation[];
  skills: SkillSummary[];
  /** 当前页（1 起） */
  page: number;
  /** 每页条数 */
  pageSize?: number;
  onPageChange: (page: number) => void;
  /** 当前激活引用角标 */
  activeCitationIndex?: number | null;
  onSelectCitation?: (citation: Citation) => void;
  /** 受控页签（点击引用角标时由外部切到 'pdf'） */
  tab?: KbDrawerTab;
  onTabChange?: (tab: KbDrawerTab) => void;
}

const TABS: { key: KbDrawerTab; label: string }[] = [
  { key: 'knowledge', label: '团队知识库' },
  { key: 'pdf', label: 'PDF 溯源' },
  { key: 'skills', label: '企业技能' },
];

export function KbDrawer(props: KbDrawerProps) {
  const {
    open,
    onClose,
    role,
    assets,
    citations,
    skills,
    page,
    pageSize = 10,
    onPageChange,
    activeCitationIndex = null,
    onSelectCitation,
    tab: controlledTab,
    onTabChange,
  } = props;

  const [innerTab, setInnerTab] = useState<KbDrawerTab>('knowledge');
  const tab = controlledTab ?? innerTab;
  const setTab = (next: KbDrawerTab) => {
    setInnerTab(next);
    onTabChange?.(next);
  };

  const totalPages = Math.max(1, Math.ceil((assets?.length ?? 0) / pageSize));
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const pageAssets = useMemo(
    () => (assets ?? []).slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [assets, currentPage, pageSize],
  );
  const activeCitation = useMemo(
    () => (citations ?? []).find((c) => c.index === activeCitationIndex) ?? null,
    [citations, activeCitationIndex],
  );

  if (!open) {
    return null;
  }

  return (
    <aside
      className="flex h-full flex-col overflow-y-auto border-l"
      style={{
        width: tokens.drawerWidth,
        backgroundColor: tokens.colors.bgSubtle,
        borderColor: tokens.colors.border,
      }}
      data-testid="kb-drawer"
      aria-label="团队知识库抽屉"
    >
      <header
        className="flex items-center justify-between px-3"
        style={{ height: tokens.headerHeight, backgroundColor: tokens.colors.navDeep }}
      >
        <span className="text-sm font-medium" style={{ color: tokens.colors.bgCanvas }}>
          团队知识库
        </span>
        <button
          type="button"
          className="rounded border px-2 py-0.5 text-xs"
          style={{
            color: tokens.colors.bgCanvas,
            borderColor: tokens.colors.bgCanvas,
            backgroundColor: tokens.colors.navDeep,
          }}
          onClick={onClose}
          data-testid="kb-drawer-close"
          aria-label="关闭抽屉"
        >
          关闭
        </button>
      </header>

      <nav className="flex border-b" style={{ borderColor: tokens.colors.border }}>
        {TABS.map((item) => {
          const active = item.key === tab;
          return (
            <button
              key={item.key}
              type="button"
              className="flex-1 px-2 py-2 text-xs"
              style={{
                color: active ? tokens.colors.primary : tokens.colors.textMuted,
                borderBottom: `2px solid ${active ? tokens.colors.primary : 'transparent'}`,
                backgroundColor: tokens.colors.bgSubtle,
              }}
              onClick={() => setTab(item.key)}
              data-testid={`kb-drawer-tab-${item.key}`}
            >
              {item.label}
            </button>
          );
        })}
      </nav>

      <div className="flex-1 p-3">
        {tab === 'knowledge' ? (
          <section className="flex flex-col gap-2" data-testid="kb-knowledge-panel">
            {pageAssets.length === 0 ? (
              <div
                className="rounded border p-4 text-center text-sm"
                style={{
                  borderColor: tokens.colors.border,
                  backgroundColor: tokens.colors.bgCanvas,
                  color: tokens.colors.textMuted,
                }}
                data-testid="kb-knowledge-empty"
              >
                暂无知识库文档，SSE 同步后将自动出现。
              </div>
            ) : (
              <ul className="flex flex-col gap-2">
                {pageAssets.map((asset) => (
                  <li
                    key={asset.asset_id}
                    className="rounded border p-2"
                    style={{
                      borderColor: tokens.colors.border,
                      backgroundColor: tokens.colors.bgCanvas,
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm" style={{ color: tokens.colors.textMain }}>
                        {asset.title}
                      </span>
                      {asset.synced ? (
                        <span
                          className="inline-block h-2 w-2 rounded-full"
                          style={{ backgroundColor: tokens.colors.success }}
                          title="已同步"
                          data-testid="kb-asset-synced-dot"
                        />
                      ) : null}
                    </div>
                    <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
                      {asset.dept_name ? `${asset.dept_name} · ` : ''}
                      更新于 {asset.updated_at}
                    </p>
                    <div className="mt-2 flex gap-2">
                      <button
                        type="button"
                        className="rounded border px-2 py-0.5 text-xs"
                        style={{
                          color: tokens.colors.primary,
                          borderColor: tokens.colors.primary,
                          backgroundColor: tokens.colors.bgCanvas,
                        }}
                        data-testid={`kb-asset-view-${asset.asset_id}`}
                      >
                        查看
                      </button>
                      <button
                        type="button"
                        className="rounded border px-2 py-0.5 text-xs"
                        style={{
                          color: tokens.colors.textMuted,
                          borderColor: tokens.colors.border,
                          backgroundColor: tokens.colors.bgCanvas,
                        }}
                        data-testid={`kb-asset-download-${asset.asset_id}`}
                      >
                        下载
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <div
              className="flex items-center justify-between rounded border p-2"
              style={{ borderColor: tokens.colors.border, backgroundColor: tokens.colors.bgCanvas }}
              data-testid="kb-pagination"
            >
              <button
                type="button"
                className="rounded border px-2 py-0.5 text-xs disabled:opacity-50"
                style={{
                  color: tokens.colors.textMuted,
                  borderColor: tokens.colors.border,
                  backgroundColor: tokens.colors.bgCanvas,
                }}
                disabled={currentPage <= 1}
                onClick={() => onPageChange(currentPage - 1)}
                data-testid="kb-page-prev"
              >
                上一页
              </button>
              <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
                第 {currentPage} / {totalPages} 页
              </span>
              <button
                type="button"
                className="rounded border px-2 py-0.5 text-xs disabled:opacity-50"
                style={{
                  color: tokens.colors.textMuted,
                  borderColor: tokens.colors.border,
                  backgroundColor: tokens.colors.bgCanvas,
                }}
                disabled={currentPage >= totalPages}
                onClick={() => onPageChange(currentPage + 1)}
                data-testid="kb-page-next"
              >
                下一页
              </button>
            </div>
          </section>
        ) : null}

        {tab === 'pdf' ? (
          <section className="flex flex-col gap-3" data-testid="kb-pdf-panel">
            <QuoteList
              citations={citations}
              activeIndex={activeCitationIndex}
              onSelect={onSelectCitation}
            />
            <div
              className="relative rounded border"
              style={{
                borderColor: tokens.colors.border,
                backgroundColor: tokens.colors.bgCanvas,
                minHeight: 220,
              }}
              data-testid="kb-pdf-canvas"
            >
              <BboxOverlay
                bbox={activeCitation ? activeCitation.bbox : null}
                label={activeCitation ? `[${activeCitation.index}] 第 ${activeCitation.page_no} 页` : undefined}
              />
              {!activeCitation ? (
                <p
                  className="p-3 text-sm"
                  style={{ color: tokens.colors.textMuted }}
                  data-testid="kb-pdf-empty"
                >
                  点击引用角标以定位原文红框。
                </p>
              ) : null}
            </div>
          </section>
        ) : null}

        {tab === 'skills' ? <SkillRunPanel role={role} skills={skills} /> : null}
      </div>
    </aside>
  );
}

export default KbDrawer;
