import type { AuditViewResponse } from '../lib/types';
import { formatNumber, latestDailyRow, sumNumber } from '../lib/view';
import { pickNumber, pickText } from '../lib/api';
import { tokens } from '../theme/tokens';

/**
 * src/components/DailyChatMetricsCards.tsx —— 数据区一：日活对话指标卡
 * （数据源 v_jty_daily_chat_metrics；期望列口径见实施方案 §6.3，宽松取列）。
 */

export interface DailyChatMetricsCardsProps {
  resp: AuditViewResponse | null;
  error: string | null;
  loading: boolean;
}

interface MetricCardSpec {
  label: string;
  keys: readonly string[];
  hint: string;
}

const CARDS: readonly MetricCardSpec[] = [
  { label: '日活用户（DAU）', keys: ['dau_users'], hint: '最新统计日去重用户数' },
  { label: '活跃会话', keys: ['active_sessions'], hint: '最新统计日去重会话数' },
  { label: '用户提问数', keys: ['user_questions'], hint: '窗口内用户消息合计' },
  { label: 'AI 回答数', keys: ['ai_answers'], hint: '窗口内 AI 消息合计' },
];

export function DailyChatMetricsCards({ resp, error, loading }: DailyChatMetricsCardsProps) {
  const latest = latestDailyRow(resp);
  const statDate = latest === null ? null : pickText(latest, ['stat_date']);
  const questionSum = sumNumber(resp?.rows ?? [], ['user_questions']);
  const answerSum = sumNumber(resp?.rows ?? [], ['ai_answers']);

  return (
    <section className="jty-card p-3" data-testid="ops-daily-metrics">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="text-sm font-semibold" style={{ color: tokens.colors.textMain }}>
          日活对话指标
        </h2>
        {loading ? (
          <span className="text-xs" style={{ color: tokens.colors.textMuted }}>加载中…</span>
        ) : error !== null ? (
          <span className="text-xs" style={{ color: tokens.colors.danger }}>{error}</span>
        ) : (
          <span
            className="inline-block h-2 w-2 rounded-full"
            style={{ backgroundColor: tokens.colors.success }}
            title="数据加载正常"
            data-testid="ops-daily-metrics-ok-dot"
          />
        )}
        <span className="ml-auto text-xs" style={{ color: tokens.colors.textMuted }}>
          {statDate !== null ? `统计日期：${statDate}` : '数据源：v_jty_daily_chat_metrics'}
        </span>
      </div>
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {CARDS.map((card) => {
          const value = latest === null ? null : pickNumber(latest, card.keys);
          return (
            <div key={card.label} className="rounded border p-2" style={{ borderColor: tokens.colors.border }}>
              <p className="text-xs" style={{ color: tokens.colors.textMuted }}>{card.label}</p>
              <p className="mt-1 text-xl font-semibold" style={{ color: tokens.colors.textMain }}>
                {value === null ? '--' : formatNumber(value)}
              </p>
              <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>{card.hint}</p>
            </div>
          );
        })}
      </div>
      <p className="mt-2 text-xs" style={{ color: tokens.colors.textMuted }}>
        窗口合计：用户提问 {formatNumber(questionSum)} 次 · AI 回答 {formatNumber(answerSum)} 条
      </p>
    </section>
  );
}

export default DailyChatMetricsCards;
