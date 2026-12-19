/*
 * 领导专属安全问数 · 单页安全校验页（契约 K3 / ui-spec §4-A）：
 * 顶栏（返回工作台 + 标题 + 口径版本徽章）+ 语句输入区（安全校验 / 清空）
 * + 校验结论区（通过 / 拦截 + 原因列表 + 改写后的安全语句）。
 * 401（登录已失效）与 403（无权访问）分别转固定中文提示页；
 * 业务错误以统一中文提示条呈现。只调用语句校验服务，不提供自然语言提问入口（契约 K3）。
 *
 * F7（输入与结论的状态衔接）：页面状态（输入草稿 + 提示条 + 校验阶段）统一由
 * lib/appState.ts 的 pageReducer 承载（纯函数，行为级单测覆盖）：
 *   - F7a：输入由空变为非空 → 撤下「请先输入」提示；发起新一轮校验前也先清掉残留提示；
 *   - F7b：输入发生变化 → 结论区与业务错误提示一并回到初始空态（需重新点「安全校验」）。
 * 本文件只做「事件 → 动作」的绑定，状态迁移规则只有状态机一处真源。
 *
 * F7c（回归修复）：业务错误提示条的「关闭」只撤错误条（errorDismissed），
 * **不得连带清空输入框**（clear 是「清空」按钮专用动作）。
 */
import { useCallback, useReducer } from 'react';
import AuthNotice from './components/AuthNotice';
import NoticeBanner from './components/NoticeBanner';
import QueryPanel from './components/QueryPanel';
import ResultPanel from './components/ResultPanel';
import TopBar from './components/TopBar';
import { ApiError, authErrorKind, validateQuery } from './lib/api';
import { initialPageState, pageReducer } from './lib/appState';
import type { PageState } from './lib/appState';

interface AppProps {
  /** 仅供行为级单测注入初始页面状态（生产入口恒为初始空态） */
  initialPage?: PageState;
}

export default function App({ initialPage = initialPageState }: AppProps = {}) {
  const [page, dispatch] = useReducer(pageReducer, initialPage);
  const { draft, notice, status } = page;

  const handleValidate = useCallback(async (): Promise<void> => {
    const statement = draft.trim();
    // F7a：发起新一轮校验前先清掉上一轮残留的提示条（输入为空则给出「请先输入」提示）
    dispatch({ type: 'validateRequested' });
    if (statement.length === 0) {
      return;
    }
    try {
      const result = await validateQuery(statement);
      dispatch({ type: 'validateSuccess', result });
    } catch (error) {
      const kind = authErrorKind(error);
      if (kind === 'unauthenticated') {
        dispatch({ type: 'validateUnauthenticated' });
        return;
      }
      if (kind === 'denied') {
        dispatch({ type: 'validateDenied' });
        return;
      }
      const text = error instanceof ApiError ? error.message : '操作失败，请稍后重试';
      dispatch({ type: 'validateError', message: text });
    }
  }, [draft]);

  const handleDraftChange = useCallback((value: string): void => {
    // F7a / F7b：输入变化 → 撤下「请先输入」提示 + 结论区回到初始空态
    dispatch({ type: 'draftChanged', value });
  }, []);

  const handleClear = useCallback((): void => {
    dispatch({ type: 'clear' });
  }, []);

  if (status.phase === 'denied' || status.phase === 'unauthenticated') {
    return (
      <div className="flex h-full flex-col">
        <TopBar title="领导专属安全问数" />
        <AuthNotice kind={status.phase} />
      </div>
    );
  }

  const busy = status.phase === 'validating';

  return (
    <div className="flex h-full flex-col">
      <TopBar title="领导专属安全问数" />
      {notice !== null ? (
        <div className="px-5 pt-3">
          <NoticeBanner
            kind="error"
            text={notice}
            onClose={() => dispatch({ type: 'noticeClosed' })}
          />
        </div>
      ) : null}
      {status.phase === 'error' ? (
        <div className="px-5 pt-3">
          <NoticeBanner kind="error" text={status.message} onClose={() => dispatch({ type: 'errorDismissed' })} />
        </div>
      ) : null}
      <main className="mx-auto w-full max-w-3xl flex-1 px-5 py-5">
        <QueryPanel
          value={draft}
          busy={busy}
          onChange={handleDraftChange}
          onValidate={() => {
            void handleValidate();
          }}
          onClear={handleClear}
        />
        <div className="mt-4">
          {status.phase === 'result' ? <ResultPanel result={status.result} /> : null}
          {status.phase === 'validating' ? (
            <p className="text-sm text-text-muted">正在校验，请稍候…</p>
          ) : null}
        </div>
      </main>
    </div>
  );
}
