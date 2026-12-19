import { useEffect, useRef, useState } from 'react';
import {
  ABOUT_LABEL,
  ABOUT_LINES,
  ABOUT_TITLE,
  EXPORT_LABEL,
  TIME_RANGE_LABEL,
} from '../lib/labels';
import { TIME_RANGE_OPTIONS } from '../lib/types';
import type { TimeRange } from '../lib/types';
import { OpsHeaderShell } from './OpsHeaderShell';
import { OpsSelect } from './OpsSelect';

/**
 * src/components/OpsTopBar.tsx —— 深海蓝顶栏（ui-spec 第 4 节 B）
 *
 * 左：「← 返回工作台」+ 页面标题（16px）；右：「关于」说明入口 + 时间范围 + 导出报表。
 * 不设副标题（品牌全称由主工作台承载）。顶栏处于文档流内，不使用固定定位。
 * 「关于」浮层用通俗中文说明数据范围与口径，代替此前散落在各卡片脚注里的数据来源小字。
 * 仅管理员可见（RBAC 入口在主工作台侧栏，本页不涉及菜单与角色配置）。
 */

/** 「关于」浮层内容（纯展示组件，可单独渲染核验文案） */
export function OpsAboutPanel() {
  return (
    <div className="jty-popover" role="dialog" aria-label={ABOUT_TITLE} data-testid="ops-about-panel">
      <p className="jty-section-title">{ABOUT_TITLE}</p>
      <ul className="jty-about-list">
        {ABOUT_LINES.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

/** 「关于」入口：点击展开 / 收起；点击浮层外或按 Esc 键关闭 */
export function OpsAboutPopover() {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const handlePointerDown = (event: MouseEvent): void => {
      if (rootRef.current !== null && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  return (
    <div className="relative" ref={rootRef}>
      <button
        type="button"
        className="jty-control jty-btn-ghost-topbar"
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label={ABOUT_LABEL}
        onClick={() => setOpen((value) => !value)}
        data-testid="ops-about-toggle"
      >
        <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
          <circle cx="7" cy="7" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
          <path d="M7 6.2v3.3" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
          <circle cx="7" cy="4.2" r="0.75" fill="currentColor" />
        </svg>
        {ABOUT_LABEL}
      </button>
      {open ? <OpsAboutPanel /> : null}
    </div>
  );
}

export interface OpsTopBarProps {
  /** 当前时间范围（只作用于时序数据区） */
  timeRange: TimeRange;
  /** 切换时间范围 */
  onTimeRangeChange: (range: TimeRange) => void;
  /** 导出当前页签所见范围的数据 */
  onExport: () => void;
  /** 当前页签数据尚未加载成功时禁用导出 */
  exportDisabled: boolean;
}

export function OpsTopBar({ timeRange, onTimeRangeChange, onExport, exportDisabled }: OpsTopBarProps) {
  return (
    <OpsHeaderShell testId="ops-topbar">
      <div className="ml-auto flex shrink-0 items-center gap-2">
        <OpsAboutPopover />
        <label className="jty-topbar-label hidden sm:inline" htmlFor="ops-time-range">
          {TIME_RANGE_LABEL}
        </label>
        <OpsSelect
          id="ops-time-range"
          value={timeRange}
          options={TIME_RANGE_OPTIONS}
          onChange={onTimeRangeChange}
          testId="ops-time-range"
        />
        <button
          type="button"
          className="jty-control jty-btn-topbar"
          onClick={onExport}
          disabled={exportDisabled}
          data-testid="ops-export"
        >
          {EXPORT_LABEL}
        </button>
      </div>
    </OpsHeaderShell>
  );
}

export default OpsTopBar;
