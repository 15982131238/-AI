import { useMemo, useState } from 'react';
import BboxOverlay from './components/BboxOverlay';
import KbAssetChart from './components/KbAssetChart';
import KbDrawer from './components/KbDrawer';
import type { UserRole } from './lib/role';
import type { Citation, KbAsset, KbDrawerTab, SkillSummary } from './lib/types';
import { tokens } from './theme/tokens';

/**
 * src/App.tsx —— 骨架页：三栏蓝白工作台（顶栏 + 左导航 + 主画布 + 右侧知识库抽屉）。
 * 仅骨架与组件结构演示，真实数据由 Phase 1C 联调接入；此处为合成占位数据。
 */

const DEMO_ASSETS: KbAsset[] = [
  {
    asset_id: 'demo-001',
    asset_type: 'document',
    title: '公路桥梁抗震设计规范（合成示例）',
    dept_name: '桥梁一所',
    updated_at: '2026-11-20 09:30',
    synced: true,
  },
  {
    asset_id: 'demo-002',
    asset_type: 'document',
    title: '山区特大桥设计要点（合成示例）',
    dept_name: '桥梁一所',
    updated_at: '2026-11-21 14:05',
    synced: true,
  },
  {
    asset_id: 'demo-003',
    asset_type: 'folder',
    title: '06-历史典型项目案例（合成示例）',
    dept_name: '全院',
    updated_at: '2026-11-22 08:12',
    synced: false,
  },
];

const DEMO_CITATIONS: Citation[] = [
  {
    index: 1,
    source_title: '公路桥梁抗震设计规范（合成示例）.pdf',
    page_no: 42,
    bbox: [120, 260, 880, 410],
    quote:
      '塑性铰区按能力保护原则设计，墩柱延性指标应满足延性系数要求；高墩大跨结构需叠加桥隧衔接段地形时程分析，'
      + '并对关键部位进行二次非线性分析。',
  },
  {
    index: 2,
    source_title: '山区特大桥设计要点（合成示例）.pdf',
    page_no: 7,
    bbox: [60, 120, 940, 300],
    quote: '高墩大跨需叠加桥隧衔接段地形时程分析。',
  },
];

const DEMO_SKILLS: SkillSummary[] = [
  {
    skill_id: 'skill-demo-001',
    name: '院标 PPT 生成技能（合成示例）',
    version: 'v2.4',
    description: '离线生成汇报 PPT，桌面端沙箱执行。',
    package_size: '12.4 MB',
  },
];

export default function App() {
  const [role] = useState<UserRole>('employee');
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [tab, setTab] = useState<KbDrawerTab>('knowledge');
  const [page, setPage] = useState(1);
  const [activeCitationIndex, setActiveCitationIndex] = useState<number | null>(null);

  const activeCitation = useMemo(
    () => DEMO_CITATIONS.find((c) => c.index === activeCitationIndex) ?? null,
    [activeCitationIndex],
  );

  const onSelectCitation = (citation: Citation) => {
    setActiveCitationIndex(citation.index);
    setTab('pdf');
    setDrawerOpen(true);
  };

  return (
    <div className="flex h-full flex-col">
      <header
        className="flex items-center justify-between px-4"
        style={{ height: tokens.headerHeight, backgroundColor: tokens.colors.navDeep }}
      >
        <span className="text-sm font-medium" style={{ color: tokens.colors.bgCanvas }}>
          四川省交通勘察设计研究院 · 智汇交通 AI 平台
        </span>
        <div className="flex items-center gap-3">
          <span className="text-xs" style={{ color: tokens.colors.bgCanvas }}>
            模型：DeepSeek Flash（OpenAI 兼容）
          </span>
          <button
            type="button"
            className="rounded border px-2 py-1 text-xs"
            style={{
              color: tokens.colors.bgCanvas,
              borderColor: tokens.colors.bgCanvas,
              backgroundColor: tokens.colors.navDeep,
            }}
            onClick={() => setDrawerOpen((v) => !v)}
            data-testid="app-toggle-drawer"
          >
            知识库/技能抽屉
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <nav
          className="flex flex-col gap-2 p-3"
          style={{ width: tokens.navWidth, backgroundColor: tokens.colors.bgSubtle }}
          data-testid="app-left-nav"
        >
          <button
            type="button"
            className="rounded px-3 py-2 text-left text-sm"
            style={{
              color: tokens.colors.bgCanvas,
              backgroundColor: tokens.colors.primary,
              border: '1px solid ' + tokens.colors.primary,
            }}
          >
            新建对话
          </button>
          <span className="text-xs font-medium" style={{ color: tokens.colors.textMuted }}>
            应用中心
          </span>
          <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
            企业技能库（只读下载）
          </span>
          <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
            历史对话
          </span>
          <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
            当前角色：普通员工
          </span>
        </nav>

        <main
          className="flex min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-4"
          style={{ backgroundColor: tokens.colors.bgCanvas }}
          data-testid="app-canvas"
        >
          <div className="jty-card p-3">
            <p className="text-sm" style={{ color: tokens.colors.textMain }}>
              依据院内《公路桥梁抗震设计规范》第 6.2.4 条：
            </p>
            <p className="mt-2 text-sm" style={{ color: tokens.colors.textMain }}>
              1. 塑性铰区按能力保护原则设计
              <button
                type="button"
                className="ml-1 rounded border px-1 text-xs"
                style={{
                  color: tokens.colors.primary,
                  borderColor: tokens.colors.primary,
                  backgroundColor: tokens.colors.bgCanvas,
                }}
                onClick={() => onSelectCitation(DEMO_CITATIONS[0])}
                data-testid="app-citation-1"
              >
                [1]
              </button>
            </p>
            <p className="mt-1 text-sm" style={{ color: tokens.colors.textMain }}>
              2. 高墩大跨需叠加桥隧衔接段地形时程分析
              <button
                type="button"
                className="ml-1 rounded border px-1 text-xs"
                style={{
                  color: tokens.colors.primary,
                  borderColor: tokens.colors.primary,
                  backgroundColor: tokens.colors.bgCanvas,
                }}
                onClick={() => onSelectCitation(DEMO_CITATIONS[1])}
                data-testid="app-citation-2"
              >
                [2]
              </button>
            </p>
          </div>

          <div
            className="relative rounded border p-3"
            style={{ borderColor: tokens.colors.border, backgroundColor: tokens.colors.bgCanvas }}
            data-testid="app-doc-canvas"
          >
            <p className="text-xs" style={{ color: tokens.colors.textMuted }}>
              文档阅读画布（合成示例）
            </p>
            <BboxOverlay
              bbox={activeCitation ? activeCitation.bbox : null}
              label={activeCitation ? `[${activeCitation.index}] 第 ${activeCitation.page_no} 页` : undefined}
            />
          </div>

          <div className="jty-card p-3">
            <p className="mb-2 text-xs" style={{ color: tokens.colors.textMuted }}>
              知识资产分布
            </p>
            <KbAssetChart categories={['规范', '要点', '案例']} values={[42, 18, 9]} />
          </div>
        </main>

        {drawerOpen ? (
          <KbDrawer
            open={drawerOpen}
            onClose={() => setDrawerOpen(false)}
            role={role}
            assets={DEMO_ASSETS}
            citations={DEMO_CITATIONS}
            skills={DEMO_SKILLS}
            page={page}
            onPageChange={setPage}
            activeCitationIndex={activeCitationIndex}
            onSelectCitation={onSelectCitation}
            tab={tab}
            onTabChange={setTab}
          />
        ) : null}
      </div>
    </div>
  );
}
