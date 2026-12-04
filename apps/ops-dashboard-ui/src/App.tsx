import { useCallback, useEffect, useState } from 'react';
import AuditEventsTable from './components/AuditEventsTable';
import DailyChatMetricsCards from './components/DailyChatMetricsCards';
import DeptTokenChart from './components/DeptTokenChart';
import KbAssetSummaryCard from './components/KbAssetSummaryCard';
import OpsTopBar from './components/OpsTopBar';
import { fetchAuditView } from './lib/api';
import { downloadCsv } from './lib/csv';
import type { AuditViewName, TimeRange, ViewLoadResult } from './lib/types';
import { AUDIT_VIEW_NAMES } from './lib/types';
import { filterRowsByRecentDays } from './lib/view';
import { tokens } from './theme/tokens';

/**
 * src/App.tsx —— 运营审计看板主页面（仅管理员，RBAC 入口见主工作台侧栏）
 *
 * 数据边界（宪法红线 6）：只消费 4 个只读审计视图（K3），不自建任何写接口；
 * 顶栏深海蓝白字、画布纯白，四个数据区对应四个视图。
 */

/** 初始加载态：四视图均为「未加载」（resp 与 error 同时为 null = loading） */
function makeInitialResults(): Record<AuditViewName, ViewLoadResult> {
  return {
    v_jty_daily_chat_metrics: { viewName: 'v_jty_daily_chat_metrics', resp: null, error: null },
    v_jty_dept_token_usage: { viewName: 'v_jty_dept_token_usage', resp: null, error: null },
    v_jty_kb_asset_summary: { viewName: 'v_jty_kb_asset_summary', resp: null, error: null },
    v_jty_audit_events: { viewName: 'v_jty_audit_events', resp: null, error: null },
  };
}

export default function App() {
  const [results, setResults] = useState<Record<AuditViewName, ViewLoadResult>>(makeInitialResults);
  const [loading, setLoading] = useState(true);
  const [reloadTick, setReloadTick] = useState(0);
  const [timeRange, setTimeRange] = useState<TimeRange>('30d');

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    setLoading(true);
    void Promise.all(
      AUDIT_VIEW_NAMES.map(async (viewName): Promise<ViewLoadResult | null> => {
        try {
          const resp = await fetchAuditView(viewName, controller.signal);
          return { viewName, resp, error: null };
        } catch (cause) {
          if (controller.signal.aborted || cancelled) {
            return null;
          }
          return {
            viewName,
            resp: null,
            error: cause instanceof Error ? cause.message : '未知加载错误',
          };
        }
      }),
    ).then((settled) => {
      if (cancelled) {
        return;
      }
      const next = makeInitialResults();
      for (const item of settled) {
        if (item !== null) {
          next[item.viewName] = item;
        }
      }
      setResults(next);
      setLoading(false);
    });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [reloadTick]);

  const auditResult = results.v_jty_audit_events;

  const handleExport = useCallback(() => {
    const resp = auditResult.resp;
    if (resp === null) {
      return;
    }
    const filtered = filterRowsByRecentDays(resp, ['event_time'], timeRange);
    const rows = filtered.length > 0 ? filtered : resp.rows;
    downloadCsv('jty_audit_events.csv', resp.columns, rows);
  }, [auditResult.resp, timeRange]);

  const allFailed = !loading && AUDIT_VIEW_NAMES.every((name) => results[name].error !== null);

  return (
    <div className="flex h-full flex-col" style={{ backgroundColor: tokens.colors.bgCanvas }}>
      <OpsTopBar
        timeRange={timeRange}
        onTimeRangeChange={setTimeRange}
        onExport={handleExport}
        exportDisabled={auditResult.resp === null}
      />

      {allFailed ? (
        <div className="px-3 pt-3">
          <div
            className="rounded border p-2 text-xs"
            style={{ borderColor: tokens.colors.danger, color: tokens.colors.danger }}
            data-testid="ops-all-failed-banner"
          >
            数据源不可达：/ext-api/v1/audit/views/ 四个只读视图拉取全部失败，
            请确认 jty-extensions 服务与同域 Nginx 反代已就绪后重试。
            <button
              type="button"
              className="ml-2 rounded border px-2 py-0.5"
              style={{ borderColor: tokens.colors.danger, color: tokens.colors.danger }}
              onClick={() => setReloadTick((tick) => tick + 1)}
              data-testid="ops-retry"
            >
              重试
            </button>
          </div>
        </div>
      ) : null}

      <main className="flex flex-1 flex-col gap-3 overflow-y-auto p-3" data-testid="ops-canvas">
        <DailyChatMetricsCards
          resp={results.v_jty_daily_chat_metrics.resp}
          error={results.v_jty_daily_chat_metrics.error}
          loading={loading}
        />
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <DeptTokenChart
            resp={results.v_jty_dept_token_usage.resp}
            error={results.v_jty_dept_token_usage.error}
            loading={loading}
            timeRange={timeRange}
          />
          <KbAssetSummaryCard
            resp={results.v_jty_kb_asset_summary.resp}
            error={results.v_jty_kb_asset_summary.error}
            loading={loading}
          />
        </div>
        <AuditEventsTable
          resp={auditResult.resp}
          error={auditResult.error}
          loading={loading}
          timeRange={timeRange}
        />
      </main>
    </div>
  );
}
