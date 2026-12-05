import type { KeyboardEvent } from 'react';
import { DASHBOARD_TABS } from '../lib/labels';
import type { DashboardTab } from '../lib/labels';

/**
 * src/components/OpsTabs.tsx —— 页签栏（恰两个页签）
 *
 * 「敏感操作与安全审计记录」与「知识空间明细」（ui-spec 第 4 节 B「布局落地口径」）。
 * 「待复核清单」「技能下载排行」待数据接入后再启用，当前不渲染任何空壳。
 * 支持左右方向键切换（无障碍页签交互惯例）。
 */

export interface OpsTabsProps {
  active: DashboardTab;
  onChange: (tab: DashboardTab) => void;
}

export function OpsTabs({ active, onChange }: OpsTabsProps) {
  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number): void => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') {
      return;
    }
    event.preventDefault();
    const delta = event.key === 'ArrowRight' ? 1 : -1;
    const nextIndex = (index + delta + DASHBOARD_TABS.length) % DASHBOARD_TABS.length;
    const next = DASHBOARD_TABS[nextIndex];
    onChange(next.key);
    document.getElementById(`ops-tab-${next.key}`)?.focus();
  };

  return (
    <div className="jty-tablist" role="tablist" data-testid="ops-tabs">
      {DASHBOARD_TABS.map((tab, index) => {
        const selected = active === tab.key;
        return (
          <button
            key={tab.key}
            type="button"
            role="tab"
            id={`ops-tab-${tab.key}`}
            aria-selected={selected}
            aria-controls={`ops-tabpanel-${tab.key}`}
            tabIndex={selected ? 0 : -1}
            className="jty-tab"
            onClick={() => onChange(tab.key)}
            onKeyDown={(event) => handleKeyDown(event, index)}
            data-testid={`ops-tab-${tab.key}`}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

export default OpsTabs;
