import type { TimeRange } from '../lib/types';
import { TIME_RANGE_OPTIONS } from '../lib/types';
import { tokens } from '../theme/tokens';

/**
 * src/components/OpsTopBar.tsx —— 深海蓝顶栏（ui-spec §4.B：高 56px、白字、
 * 返回工作台 / 标题 / 时间范围 / 导出报表）。仅管理员可见（RBAC 入口在主工作台侧）。
 */

export interface OpsTopBarProps {
  /** 当前时间范围 */
  timeRange: TimeRange;
  /** 切换时间范围 */
  onTimeRangeChange: (range: TimeRange) => void;
  /** 导出当前审计事件 CSV */
  onExport: () => void;
  /** 审计事件尚未加载成功时禁用导出 */
  exportDisabled: boolean;
}

export function OpsTopBar({ timeRange, onTimeRangeChange, onExport, exportDisabled }: OpsTopBarProps) {
  return (
    <header
      className="flex items-center justify-between px-4"
      style={{ height: tokens.headerHeight, backgroundColor: tokens.colors.navDeep }}
      data-testid="ops-topbar"
    >
      <div className="flex items-center gap-4">
        <a
          href="/"
          className="text-xs underline-offset-4 hover:underline"
          style={{ color: tokens.colors.bgCanvas }}
          data-testid="ops-back-workbench"
        >
          返回工作台
        </a>
        <span className="text-sm font-semibold" style={{ color: tokens.colors.bgCanvas }}>
          交勘院 AI 运营与安全审计看板
        </span>
        <span className="text-xs opacity-80" style={{ color: tokens.colors.bgCanvas }}>
          四川省交通勘察设计研究院 · 智汇交通 AI 平台
        </span>
      </div>
      <div className="flex items-center gap-2">
        <label className="text-xs" style={{ color: tokens.colors.bgCanvas }} htmlFor="ops-time-range">
          时间范围
        </label>
        <select
          id="ops-time-range"
          className="rounded border px-2 py-1 text-xs"
          style={{
            color: tokens.colors.bgCanvas,
            borderColor: tokens.colors.bgCanvas,
            backgroundColor: tokens.colors.navDeep,
          }}
          value={timeRange}
          onChange={(event) => onTimeRangeChange(event.target.value as TimeRange)}
          data-testid="ops-time-range"
        >
          {TIME_RANGE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value} style={{ color: tokens.colors.textMain }}>
              {option.label}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="rounded border px-2 py-1 text-xs"
          style={{
            color: tokens.colors.bgCanvas,
            borderColor: tokens.colors.bgCanvas,
            backgroundColor: tokens.colors.navDeep,
          }}
          onClick={onExport}
          disabled={exportDisabled}
          data-testid="ops-export"
        >
          导出报表
        </button>
      </div>
    </header>
  );
}

export default OpsTopBar;
