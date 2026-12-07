import type { ReactElement } from 'react';
import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import App from '../../App';
import { AuditDetailRow, AuditEventsTable, AuditRecordRow } from '../AuditEventsTable';
import DeptCallChart from '../DeptCallChart';
import KbSpaceTable from '../KbSpaceTable';
import { OpsErrorBanner } from '../OpsErrorBanner';
import { OpsKpiCards } from '../OpsKpiCards';
import { OpsAboutPanel, OpsTopBar } from '../OpsTopBar';
import { OpsTabs } from '../OpsTabs';
import TokenTrendChart from '../TokenTrendChart';
import { SECURITY_BLOCKED_ACTIONS } from '../../lib/auditActions';
import { buildKpiCards, toAuditRowModels } from '../../lib/labels';
import type { KpiCardModel } from '../../lib/labels';
import { selectAuditEvents } from '../../lib/auditActions';
import { CLIENT_TYPE, COL } from '../../lib/types';
import type { AuditViewResponse, AuditViewRow, ViewLoadResult } from '../../lib/types';
import { extractVisibleText, findBannedTerms } from '../../lib/__tests__/bannedTerms';

/**
 * 组件静态渲染测试（react-dom/server 的 renderToStaticMarkup，合成脱敏 props）。
 * 证明「用户可见面零技术术语」：对去标签后的可见文本（含提示、无障碍名称等属性值）
 * 断言不含禁用词。副作用（数据拉取、图表绘制、事件处理）在静态渲染中不执行。
 */

const NOW = new Date(2026, 11, 5, 10, 0, 0);
const noop = (): void => {};

function viewResp(columns: string[], rows: AuditViewRow[], truncated = false): AuditViewResponse {
  return { columns, rows, truncated };
}

const AUDIT_COLUMNS = ['id', COL.eventTime, COL.action, COL.targetId, COL.reason, COL.detail];

const RAW_DETAIL =
  '{"result":"failed","latency_ms":812,"trace_id":"SYNTHETIC-TRACE-0001","channel":"mcp","nested":{"inner_note":"x"}}';

const TOKEN_RESP = viewResp(
  [COL.statDate, COL.deptName, COL.clientType, COL.callCount, COL.promptTokens, COL.completionTokens],
  [
    { [COL.statDate]: '2026-11-27', [COL.deptName]: '合成部门甲', [COL.clientType]: CLIENT_TYPE.web, [COL.callCount]: 30, [COL.promptTokens]: 1000, [COL.completionTokens]: 500 },
    { [COL.statDate]: '2026-12-01', [COL.deptName]: '合成部门乙', [COL.clientType]: CLIENT_TYPE.web, [COL.callCount]: 12, [COL.promptTokens]: 800, [COL.completionTokens]: 200 },
  ],
);

const AUDIT_RESP = viewResp(AUDIT_COLUMNS, [
  { id: 'SYNTHETIC-ID-0001', [COL.eventTime]: '2026-11-27T09:12:33', [COL.action]: SECURITY_BLOCKED_ACTIONS[0], [COL.targetId]: 'SYNTHETIC-APP-0001', [COL.reason]: '合成说明：发布前检查未通过', [COL.detail]: RAW_DETAIL },
  { id: 'SYNTHETIC-ID-0002', [COL.eventTime]: '2026-11-26T08:00:00', [COL.action]: 'some.unknown_action', [COL.targetId]: null, [COL.reason]: null, [COL.detail]: '不是结构化文本' },
]);

const KB_RESP = viewResp(
  [COL.spaceName, COL.docCount, COL.folderCount, COL.lastUpdatedAt],
  [
    { [COL.spaceName]: '合成知识空间甲', [COL.docCount]: 120, [COL.folderCount]: 9, [COL.lastUpdatedAt]: '2026-11-20T10:00:00' },
    { [COL.spaceName]: '合成知识空间乙', [COL.docCount]: 35, [COL.folderCount]: 4, [COL.lastUpdatedAt]: null },
  ],
);

const EMPTY_RESP = viewResp([], []);

function ready(viewName: ViewLoadResult['viewName'], resp: AuditViewResponse): ViewLoadResult {
  return { viewName, resp, error: null };
}

const KPIS = buildKpiCards(
  ready('v_jty_daily_chat_metrics', viewResp([COL.statDate, COL.dauUsers], [{ [COL.statDate]: '2026-11-27', [COL.dauUsers]: 158 }])),
  ready('v_jty_dept_token_usage', TOKEN_RESP),
  ready('v_jty_kb_asset_summary', KB_RESP),
  ready('v_jty_audit_events', AUDIT_RESP),
  '30d',
  NOW,
);

describe('渲染后文本不含禁用词', () => {
  it('全部展示组件 × 各种状态：去标签后的可见文本不含禁用词', () => {
    const manyRows: AuditViewRow[] = Array.from({ length: 60 }, (_, index) => ({
      [COL.eventTime]: `2026-11-${String((index % 23) + 6).padStart(2, '0')}T09:00:00`,
      [COL.action]: 'some.unknown_action',
      [COL.targetId]: `SYNTHETIC-APP-${String(index).padStart(4, '0')}`,
      [COL.reason]: '合成说明',
      [COL.detail]: RAW_DETAIL,
    }));
    const unsettledCards: KpiCardModel[] = [
      { key: 'dau', title: '日活用户', status: 'loading', value: '', note: '' },
      { key: 'kbDocs', title: '知识库文档总数', status: 'error', value: '', note: '' },
    ];
    const cases: Array<[string, ReactElement]> = [
      ['顶栏', <OpsTopBar timeRange="30d" onTimeRangeChange={noop} onExport={noop} exportDisabled={false} />],
      ['顶栏-导出禁用', <OpsTopBar timeRange="90d" onTimeRangeChange={noop} onExport={noop} exportDisabled />],
      ['关于说明', <OpsAboutPanel />],
      ['KPI 四卡', <OpsKpiCards cards={KPIS} />],
      ['KPI-加载中与失败', <OpsKpiCards cards={unsettledCards} />],
      ['加载失败横幅', <OpsErrorBanner failedCount={2} onRetry={noop} />],
      ['各部门调用分布-有数据', <DeptCallChart resp={TOKEN_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" now={NOW} />],
      ['各部门调用分布-空数据', <DeptCallChart resp={EMPTY_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" now={NOW} />],
      ['各部门调用分布-加载中', <DeptCallChart resp={null} pending refreshing={false} failed={false} timeRange="30d" now={NOW} />],
      ['各部门调用分布-加载失败', <DeptCallChart resp={null} pending={false} refreshing={false} failed timeRange="30d" now={NOW} />],
      ['Token 趋势-有数据', <TokenTrendChart resp={TOKEN_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" now={NOW} />],
      ['Token 趋势-空数据', <TokenTrendChart resp={EMPTY_RESP} pending={false} refreshing={false} failed={false} timeRange="7d" now={NOW} />],
      ['Token 趋势-加载失败', <TokenTrendChart resp={null} pending={false} refreshing={false} failed timeRange="30d" now={NOW} />],
      ['页签', <OpsTabs active="audit" onChange={noop} />],
      ['审计记录-有数据', <AuditEventsTable resp={AUDIT_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />],
      ['审计记录-空数据', <AuditEventsTable resp={EMPTY_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />],
      ['审计记录-仅安全拦截且为空', <AuditEventsTable resp={viewResp(AUDIT_COLUMNS, [{ [COL.eventTime]: '2026-11-27T09:00:00', [COL.action]: 'some.unknown_action' }])} pending={false} refreshing={false} failed={false} timeRange="30d" scope="blocked" onScopeChange={noop} now={NOW} />],
      ['审计记录-超出展示上限且平台仅提供一部分', <AuditEventsTable resp={viewResp(AUDIT_COLUMNS, manyRows, true)} pending={false} refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />],
      ['审计记录-加载中', <AuditEventsTable resp={null} pending refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />],
      ['审计记录-加载失败', <AuditEventsTable resp={null} pending={false} refreshing={false} failed timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />],
      ['审计详情行', <AuditDetailRow id="ops-audit-detail-x" details={[{ label: '处理结果', value: '失败' }]} />],
      ['审计详情行-无内容', <AuditDetailRow id="ops-audit-detail-y" details={[]} />],
      ['知识空间明细-有数据', <KbSpaceTable resp={KB_RESP} pending={false} refreshing={false} failed={false} />],
      ['知识空间明细-空数据', <KbSpaceTable resp={EMPTY_RESP} pending={false} refreshing={false} failed={false} />],
      ['知识空间明细-加载中', <KbSpaceTable resp={null} pending refreshing={false} failed={false} />],
      ['知识空间明细-加载失败', <KbSpaceTable resp={null} pending={false} refreshing={false} failed />],
      ['主页面', <App />],
    ];
    for (const [name, element] of cases) {
      const html = renderToStaticMarkup(element);
      expect(html.length, `「${name}」渲染为空`).toBeGreaterThan(0);
      expect(findBannedTerms(extractVisibleText(html)), `「${name}」的可见文本出现禁用词`).toEqual([]);
    }
  });
});

describe('空数据态', () => {
  it('首次加载中只显示「加载中…」，不提前显示「暂无数据」', () => {
    const html = renderToStaticMarkup(
      <AuditEventsTable resp={null} pending refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />,
    );
    const text = extractVisibleText(html);
    expect(text).toContain('加载中');
    expect(text).not.toContain('暂无数据');
    expect(text).not.toContain('共 0 条');
  });

  it('空数据不产生虚假的「前 N 个」文案，统一显示「暂无数据」', () => {
    const html = renderToStaticMarkup(
      <DeptCallChart resp={EMPTY_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" now={NOW} />,
    );
    const text = extractVisibleText(html);
    expect(text).toContain('暂无数据');
    expect(text).not.toContain('展示前');
    expect(text).not.toContain('个部门');
    // 无数据时不渲染图表容器
    expect(html).not.toContain('ops-dept-call-chart-canvas');
  });

  it('有数据时才渲染图表容器，并给出部门覆盖说明', () => {
    const html = renderToStaticMarkup(
      <DeptCallChart resp={TOKEN_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" now={NOW} />,
    );
    expect(html).toContain('ops-dept-call-chart-canvas');
    expect(extractVisibleText(html)).toContain('共 2 个部门');
  });
});

describe('审计记录表', () => {
  it('列名为中文；未知操作类型显示「其他操作」；原始动作名、原始列名、原始详情文本均不出现', () => {
    const html = renderToStaticMarkup(
      <AuditEventsTable resp={AUDIT_RESP} pending={false} refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />,
    );
    const text = extractVisibleText(html);
    for (const label of ['时间', '操作类型', '对象编号', '说明', '详情', '其他操作', '安全拦截', '共 2 条记录']) {
      expect(text).toContain(label);
    }
    expect(text).toContain('2026-11-27 09:12:33');
    for (const raw of ['some.unknown_action', SECURITY_BLOCKED_ACTIONS[0], COL.eventTime, COL.targetId, COL.reason, COL.detail, RAW_DETAIL, 'SYNTHETIC-TRACE', '不是结构化文本']) {
      expect(text).not.toContain(raw);
    }
  });

  it('展开详情只出现白名单内已中文化的字段', () => {
    const [first] = toAuditRowModels(selectAuditEvents(AUDIT_RESP, '30d', 'all', NOW));
    const html = renderToStaticMarkup(<AuditRecordRow row={first} open onToggle={noop} />);
    const text = extractVisibleText(html);
    for (const expected of ['处理结果', '失败', '调用渠道', '外部工具通道', '耗时（毫秒）', '812', '收起']) {
      expect(text).toContain(expected);
    }
    for (const raw of ['trace_id', 'SYNTHETIC-TRACE', 'nested', 'inner_note', 'result', 'latency_ms', 'channel', 'mcp']) {
      expect(text).not.toContain(raw);
    }
  });

  it('仅显示最近若干条时给出友好说明，不出现技术脚注', () => {
    // 样例日期全部落在近 30 天区间内（11-06 ~ 11-28）
    const rows: AuditViewRow[] = Array.from({ length: 60 }, (_, index) => ({
      [COL.eventTime]: `2026-11-${String((index % 23) + 6).padStart(2, '0')}T09:00:00`,
      [COL.action]: 'some.unknown_action',
    }));
    const html = renderToStaticMarkup(
      <AuditEventsTable resp={viewResp(AUDIT_COLUMNS, rows, true)} pending={false} refreshing={false} failed={false} timeRange="30d" scope="all" onScopeChange={noop} now={NOW} />,
    );
    const text = extractVisibleText(html);
    expect(text).toContain('仅显示最近 50 条，导出可获得当前范围内的全部 60 条；记录较多，平台仅提供了一部分');
    expect(html.match(/data-testid="ops-audit-row"/g)?.length).toBe(50);
  });
});

describe('结构与入口', () => {
  it('页签恰两个', () => {
    const html = renderToStaticMarkup(<OpsTabs active="kb" onChange={noop} />);
    expect(html.match(/role="tab"/g)?.length).toBe(2);
    expect(extractVisibleText(html)).toContain('敏感操作与安全审计记录');
    expect(extractVisibleText(html)).toContain('知识空间明细');
  });

  it('顶栏：返回工作台指向站点根路径，标题为规定文案，无副标题', () => {
    const html = renderToStaticMarkup(<OpsTopBar timeRange="30d" onTimeRangeChange={noop} onExport={noop} exportDisabled={false} />);
    expect(html).toContain('href="/"');
    const text = extractVisibleText(html);
    expect(text).toContain('返回工作台');
    expect(text).toContain('交勘院AI运营与安全审计看板');
    expect(text).toContain('导出报表');
    expect(text).not.toContain('四川省交通勘察设计研究院');
    for (const option of ['近 7 天', '近 30 天', '近 90 天']) {
      expect(text).toContain(option);
    }
  });

  it('加载失败横幅：只显示通俗提示，无失败时整个横幅不渲染', () => {
    const text = extractVisibleText(renderToStaticMarkup(<OpsErrorBanner failedCount={1} onRetry={noop} />));
    expect(text).toContain('部分数据暂时无法加载，请稍后重试');
    expect(text).toContain('重试');
    expect(renderToStaticMarkup(<OpsErrorBanner failedCount={0} onRetry={noop} />)).toBe('');
  });

  it('知识空间明细为存量区：标注「实时存量」，不显示时间范围', () => {
    const text = extractVisibleText(renderToStaticMarkup(<KbSpaceTable resp={KB_RESP} pending={false} refreshing={false} failed={false} />));
    expect(text).toContain('实时存量');
    expect(text).toContain('共 2 个知识空间，文档合计 155 份');
    expect(text).not.toContain('统计区间');
  });
});
