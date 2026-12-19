import { useCallback, useMemo, useState } from 'react';
import AuditEventsTable from './components/AuditEventsTable';
import DeptCallChart from './components/DeptCallChart';
import KbSpaceTable from './components/KbSpaceTable';
import OpsErrorBanner from './components/OpsErrorBanner';
import OpsAuthNotice from './components/OpsAuthNotice';
import OpsKpiCards from './components/OpsKpiCards';
import OpsTabs from './components/OpsTabs';
import OpsTopBar from './components/OpsTopBar';
import TokenTrendChart from './components/TokenTrendChart';
import { downloadCsv } from './lib/csv';
import {
  DASHBOARD_TABS,
  buildAuditExportTable,
  buildExportFilename,
  buildKbExportTable,
  buildKpiCards,
  tabScopeLabel,
} from './lib/labels';
import type { DashboardTab } from './lib/labels';
import type { AuditRecordScope } from './lib/auditActions';
import type { TimeRange, ViewLoadResult } from './lib/types';
import { useAuditViews } from './lib/useAuditViews';

/**
 * src/App.tsx —— 运营审计看板主页面（仅管理员，RBAC 入口见主工作台侧栏）
 *
 * 数据边界（宪法红线 6）：只消费 4 个只读审计视图，不自建任何写接口。
 * 布局（ui-spec 第 4 节 B「布局落地口径」）：
 *   顶栏（返回工作台 / 标题 / 关于 / 时间范围 / 导出）
 *   → KPI 四卡 → 左右两图（时序区）→ 页签区（审计记录 · 知识空间明细）。
 * 时间范围只作用于时序数据区；存量区标注「实时存量」。
 * 导出「所见即所得」：导出当前页签在当前筛选范围内的数据，筛选为空时导出空表。
 * 加载失败时界面只显示通俗提示，技术细节（错误原文）只进浏览器控制台。
 */

export default function App() {
  const [reloadTick, setReloadTick] = useState(0);
  const views = useAuditViews(reloadTick);
  const [timeRange, setTimeRange] = useState<TimeRange>('30d');
  const [activeTab, setActiveTab] = useState<DashboardTab>('audit');
  const [auditScope, setAuditScope] = useState<AuditRecordScope>('all');
  // 统计区间以进入页面的时刻为基准，避免停留期间「今天」漂移导致口径前后不一
  const [now] = useState(() => new Date());

  const kpis = useMemo(
    () => buildKpiCards(views.daily, views.token, views.kb, views.audit, timeRange, now),
    [views.daily, views.token, views.kb, views.audit, timeRange, now],
  );

  const activeResp = activeTab === 'audit' ? views.audit.resp : views.kb.resp;

  const handleExport = useCallback(() => {
    const tab = DASHBOARD_TABS.find((item) => item.key === activeTab);
    if (tab === undefined) {
      return;
    }
    const table = activeTab === 'audit'
      ? buildAuditExportTable(views.audit.resp, timeRange, auditScope, now)
      : buildKbExportTable(views.kb.resp);
    const filename = buildExportFilename(tab.label, tabScopeLabel(activeTab, timeRange), now);
    downloadCsv(filename, table.headers, table.rows);
  }, [activeTab, auditScope, now, timeRange, views.audit.resp, views.kb.resp]);

  const handleRetry = useCallback(() => {
    setReloadTick((tick) => tick + 1);
  }, []);

  /** 首次加载尚未返回（此时没有数据可显示） */
  const isPending = (result: ViewLoadResult): boolean => result.resp === null && result.error === null;

  // 鉴权失败（未登录 / 无权限）：整页转固定中文提示页，
  // 不渲染数据面板与「加载失败 / 重试」提示条（K3 + 冒烟清单 S2-6/S2-7）。
  if (views.authKind !== null) {
    return <OpsAuthNotice kind={views.authKind} />;
  }

  return (
    <div className="jty-page flex h-full min-w-0 flex-col" data-testid="ops-app">
      <OpsTopBar
        timeRange={timeRange}
        onTimeRangeChange={setTimeRange}
        onExport={handleExport}
        exportDisabled={activeResp === null}
      />
      <main className="flex min-w-0 flex-1 flex-col overflow-y-auto px-4 py-4" data-testid="ops-canvas">
        <div className="mx-auto flex w-full min-w-0 max-w-[1600px] flex-col gap-4">
          <OpsErrorBanner failedCount={views.failedCount} onRetry={handleRetry} />
          <OpsKpiCards cards={kpis} />
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <DeptCallChart
              resp={views.token.resp}
              pending={isPending(views.token)}
              refreshing={views.loading}
              failed={views.token.error !== null}
              timeRange={timeRange}
              now={now}
            />
            <TokenTrendChart
              resp={views.token.resp}
              pending={isPending(views.token)}
              refreshing={views.loading}
              failed={views.token.error !== null}
              timeRange={timeRange}
              now={now}
            />
          </div>
          <OpsTabs active={activeTab} onChange={setActiveTab} />
          {activeTab === 'audit' ? (
            <AuditEventsTable
              resp={views.audit.resp}
              pending={isPending(views.audit)}
              refreshing={views.loading}
              failed={views.audit.error !== null}
              timeRange={timeRange}
              scope={auditScope}
              onScopeChange={setAuditScope}
              now={now}
            />
          ) : (
            <KbSpaceTable
              resp={views.kb.resp}
              pending={isPending(views.kb)}
              refreshing={views.loading}
              failed={views.kb.error !== null}
            />
          )}
        </div>
      </main>
    </div>
  );
}
