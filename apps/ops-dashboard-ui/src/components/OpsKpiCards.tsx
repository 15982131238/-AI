import {
  KPI_GROUP_LABEL,
  LOAD_FAILED_LABEL,
  LOADING_LABEL,
} from '../lib/labels';
import type { KpiCardModel } from '../lib/labels';

/**
 * src/components/OpsKpiCards.tsx —— KPI 四卡（ui-spec 第 4 节 B「布局落地口径」）
 *
 * 日活用户 / 知识库文档总数 / Token 消耗 / 安全拦截次数。取数在 src/lib/labels.ts 的
 * buildKpiCards 完成；本组件只负责展示：标题（14px）+ 数值（24px）+ 一行辅助说明（14px）。
 */

export interface OpsKpiCardsProps {
  cards: readonly KpiCardModel[];
}

export function OpsKpiCards({ cards }: OpsKpiCardsProps) {
  return (
    <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label={KPI_GROUP_LABEL} data-testid="ops-kpi">
      {cards.map((card) => {
        const valueClass = card.status === 'ready'
          ? 'jty-kpi-value'
          : card.status === 'error'
            ? 'jty-kpi-value jty-kpi-value--muted jty-kpi-value--danger'
            : 'jty-kpi-value jty-kpi-value--muted';
        return (
          <div key={card.key} className="jty-card min-w-0 px-4 py-3" data-testid={`ops-kpi-${card.key}`}>
            <p className="jty-kpi-title">{card.title}</p>
            <p className={valueClass} data-testid={`ops-kpi-${card.key}-value`}>
              {card.status === 'ready' ? card.value : card.status === 'error' ? LOAD_FAILED_LABEL : LOADING_LABEL}
            </p>
            <p className="jty-hint" data-testid={`ops-kpi-${card.key}-note`}>
              {card.status === 'ready' ? card.note : ''}
            </p>
          </div>
        );
      })}
    </section>
  );
}

export default OpsKpiCards;
