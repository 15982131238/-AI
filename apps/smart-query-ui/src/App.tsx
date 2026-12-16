/*
 * 领导专属安全问数 · 单页安全校验页（契约 K3 / ui-spec §4-A）：
 * 顶栏（返回工作台 + 标题 + 口径版本徽章）+ 语句输入区（安全校验 / 清空）
 * + 校验结论区（通过 / 拦截 + 原因列表 + 改写后的安全语句）。
 * 401/403 统一转无权访问固定中文提示页（红线 5）；业务错误以统一中文提示条呈现。
 * 只调用语句校验服务，不提供自然语言提问入口（契约 K3）。
 */
import { useCallback, useReducer, useState } from 'react';
import NoticeBanner from './components/NoticeBanner';
import QueryPanel from './components/QueryPanel';
import ResultPanel from './components/ResultPanel';
import TopBar from './components/TopBar';
import { ApiError, validateQuery } from './lib/api';
import { appReducer, initialState } from './lib/appState';

const EMPTY_INPUT_MESSAGE = '请先输入需要校验的数据查询语句';

export default function App() {
  const [state, dispatch] = useReducer(appReducer, initialState);
  const [draft, setDraft] = useState('');
  const [notice, setNotice] = useState<string | null>(null);

  const handleValidate = useCallback(async (): Promise<void> => {
    const statement = draft.trim();
    if (statement.length === 0) {
      setNotice(EMPTY_INPUT_MESSAGE);
      return;
    }
    dispatch({ type: 'validateStart' });
    try {
      const result = await validateQuery(statement);
      dispatch({ type: 'validateSuccess', result });
    } catch (error) {
      if (error instanceof ApiError && error.kind === 'denied') {
        dispatch({ type: 'validateDenied' });
        return;
      }
      const text = error instanceof ApiError ? error.message : '操作失败，请稍后重试';
      dispatch({ type: 'validateError', message: text });
    }
  }, [draft]);

  const handleClear = useCallback((): void => {
    setDraft('');
    setNotice(null);
    dispatch({ type: 'clear' });
  }, []);

  if (state.phase === 'denied') {
    return (
      <div className="flex h-full flex-col">
        <TopBar title="领导专属安全问数" />
        <main className="flex flex-1 items-center justify-center bg-bg-canvas">
          <div className="text-center">
            <p className="text-lg text-text-main">无权访问</p>
            <p className="mt-2 text-sm text-text-muted">您没有权限使用安全问数，请联系管理员开通</p>
            <a href="/" className="mt-4 inline-block text-sm text-primary hover:underline">
              返回工作台
            </a>
          </div>
        </main>
      </div>
    );
  }

  const busy = state.phase === 'validating';

  return (
    <div className="flex h-full flex-col">
      <TopBar title="领导专属安全问数" />
      {notice !== null ? (
        <div className="px-5 pt-3">
          <NoticeBanner kind="error" text={notice} onClose={() => setNotice(null)} />
        </div>
      ) : null}
      {state.phase === 'error' ? (
        <div className="px-5 pt-3">
          <NoticeBanner kind="error" text={state.message} onClose={() => dispatch({ type: 'clear' })} />
        </div>
      ) : null}
      <main className="mx-auto w-full max-w-3xl flex-1 px-5 py-5">
        <QueryPanel
          value={draft}
          busy={busy}
          onChange={setDraft}
          onValidate={() => {
            void handleValidate();
          }}
          onClear={handleClear}
        />
        <div className="mt-4">
          {state.phase === 'result' ? <ResultPanel result={state.result} /> : null}
          {state.phase === 'validating' ? (
            <p className="text-sm text-text-muted">正在校验，请稍候…</p>
          ) : null}
        </div>
      </main>
    </div>
  );
}
