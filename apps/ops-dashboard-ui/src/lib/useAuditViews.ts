/**
 * src/lib/useAuditViews.ts —— 四个只读审计视图的加载状态（React Hook）
 *
 * 数据边界（宪法红线 6）：只读视图，不自建任何写接口；请求经 src/lib/api.ts 的薄封装。
 * 加载失败时：error 文本只进浏览器控制台供排查，界面统一显示通俗提示
 * （docs/ui-spec.md 第 6 节第 8 条：界面不得出现接口路径等技术细节）。
 *
 * 鉴权失败（未登录 / 无权限）单独归类：进入 authKind 状态，由页面渲染固定中文提示页；
 * 该状态下不产生任何 console.error（浏览器控制台须 0 Error，ui-spec 第 6 节第 4 条）。
 */

import { useEffect, useMemo, useState } from 'react';
import { AuditViewAuthError, fetchAuditView } from './api';
import { AUDIT_VIEW_NAMES, VIEW, createEmptyViewResults } from './types';
import type { AuditViewName, ViewLoadResult } from './types';

/** 鉴权失败种类：未登录（会话失效）/ 无权限。 */
export type AuthKind = 'unauthenticated' | 'denied';

/** 单个视图的失败事实（纯数据结构，供 summarizeFailures 判定）。 */
export interface ViewFailure {
  /** 失败视图名 */
  viewName: AuditViewName;
  /** 失败原因文本（仅供控制台排查，不进界面） */
  message: string;
  /** 鉴权失败种类；非鉴权失败为 null */
  authReason: AuthKind | null;
}

/** 失败汇总结果。 */
export interface FailureSummary {
  /** 鉴权失败种类（任一视图返回未登录 / 无权限即进入）；非鉴权失败为 null */
  authKind: AuthKind | null;
  /** 可进控制台的失败清单（鉴权状态下恒为空：控制台须 0 Error） */
  loggable: ViewFailure[];
}

/**
 * 失败汇总（纯函数，供单测覆盖）：
 * 任一视图出现鉴权失败即整页转固定中文提示页，此时不产生任何 console.error；
 * 全部为非鉴权失败时，失败清单逐条进控制台。
 */
export function summarizeFailures(failures: readonly ViewFailure[]): FailureSummary {
  let authKind: AuthKind | null = null;
  for (const failure of failures) {
    if (failure.authReason !== null) {
      authKind = failure.authReason;
      break;
    }
  }
  if (authKind !== null) {
    return { authKind, loggable: [] };
  }
  return { authKind: null, loggable: [...failures] };
}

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
  /** 鉴权失败种类（任一数据源返回未登录 / 无权限即进入）；null 表示非鉴权失败 */
  authKind: AuthKind | null;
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
  const [authKind, setAuthKind] = useState<AuthKind | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    setLoading(true);
    setAuthKind(null);
    const failures: ViewFailure[] = [];
    void Promise.all(
      AUDIT_VIEW_NAMES.map(async (viewName): Promise<ViewLoadResult | null> => {
        try {
          const resp = await fetchAuditView(viewName, controller.signal);
          return { viewName, resp, error: null };
        } catch (cause) {
          if (controller.signal.aborted || cancelled) {
            return null;
          }
          if (cause instanceof AuditViewAuthError) {
            failures.push({ viewName, message: cause.message, authReason: cause.reason });
            return { viewName, resp: null, error: null };
          }
          const message = cause instanceof Error ? cause.message : String(cause);
          failures.push({ viewName, message, authReason: null });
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
      const summary = summarizeFailures(failures);
      if (summary.authKind !== null) {
        // 鉴权失败：页面改渲染固定中文提示页，控制台不输出任何错误
        setAuthKind(summary.authKind);
      } else {
        for (const failure of summary.loggable) {
          // 技术细节只进浏览器控制台，不展示给用户
          console.error(`${CONSOLE_TAG} 数据加载失败`, {
            view: failure.viewName,
            reason: failure.message,
          });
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
      authKind,
    };
  }, [results, loading, authKind]);
}
