/**
 * src/lib/useAuditViews.ts —— 四个只读审计视图的加载状态（React Hook）
 *
 * 数据边界（宪法红线 6）：只读视图，不自建任何写接口；请求经 src/lib/api.ts 的薄封装。
 * 加载失败时：error 文本只进浏览器控制台供排查，界面统一显示通俗提示
 * （docs/ui-spec.md 第 6 节第 8 条：界面不得出现接口路径等技术细节）。
 */

import { useEffect, useMemo, useState } from 'react';
import { fetchAuditView } from './api';
import { AUDIT_VIEW_NAMES, VIEW, createEmptyViewResults } from './types';
import type { AuditViewName, ViewLoadResult } from './types';

export interface AuditViews {
  /** 每日对话指标（日活用户） */
  daily: ViewLoadResult;
  /** 部门 Token 用量（各部门调用分布 / Token 趋势 / Token 消耗） */
  token: ViewLoadResult;
  /** 知识库资产（知识库文档总数 / 知识空间明细） */
  kb: ViewLoadResult;
  /** 审计事件（安全拦截次数 / 敏感操作与安全审计记录） */
  audit: ViewLoadResult;
  /** 是否有加载正在进行（含重新加载） */
  loading: boolean;
  /** 加载失败的视图数 */
  failedCount: number;
}

/** 控制台排查标签（仅出现在浏览器控制台，不进入界面） */
const CONSOLE_TAG = '[运营审计看板]';

/**
 * 拉取四个只读审计视图。reloadTick 变化即重新拉取（用于「重试」）。
 * 组件卸载或重新拉取时中止在途请求，避免把过期结果写入状态。
 */
export function useAuditViews(reloadTick: number): AuditViews {
  const [results, setResults] = useState<Record<AuditViewName, ViewLoadResult>>(createEmptyViewResults);
  const [loading, setLoading] = useState(true);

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
          const message = cause instanceof Error ? cause.message : String(cause);
          // 技术细节只进浏览器控制台，不展示给用户
          console.error(`${CONSOLE_TAG} 数据加载失败`, { view: viewName, reason: message });
          return { viewName, resp: null, error: message };
        }
      }),
    ).then((settled) => {
      if (cancelled) {
        return;
      }
      const next = createEmptyViewResults();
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

  return useMemo(() => {
    const all = [results[VIEW.daily], results[VIEW.token], results[VIEW.kb], results[VIEW.audit]];
    return {
      daily: results[VIEW.daily],
      token: results[VIEW.token],
      kb: results[VIEW.kb],
      audit: results[VIEW.audit],
      loading,
      failedCount: all.filter((item) => item.error !== null).length,
    };
  }, [results, loading]);
}
