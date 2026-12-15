/*
 * 校验结果区（契约 K3）：通过 / 拦截 结论徽章 + 拦截原因列表 + 改写后的安全语句。
 * 通过态徽章使用同步绿（--jty-success，克制使用）；拦截态使用报错红（--jty-danger）。
 */

import type { ValidateResult } from '../lib/api';

interface ResultPanelProps {
  result: ValidateResult;
}

export default function ResultPanel({ result }: ResultPanelProps) {
  const passed = result.ok;
  return (
    <section className="rounded-card border border-border bg-bg-canvas p-5">
      <h2 className="text-base font-semibold text-text-main">校验结论</h2>
      <p
        className={`mt-2 inline-block rounded-card px-3 py-1 text-sm font-medium ${
          passed ? 'bg-bg-subtle text-success' : 'bg-bg-subtle text-danger'
        }`}
      >
        {passed ? '校验通过，该语句可以执行' : '已拦截，该语句不合规'}
      </p>

      {!passed && result.reasons.length > 0 ? (
        <div className="mt-4">
          <h3 className="text-sm font-medium text-text-main">拦截原因</h3>
          <ul className="mt-2 list-disc pl-5">
            {result.reasons.map((reason, index) => (
              <li key={`${index}-${reason}`} className="text-sm text-text-muted">
                {reason}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {passed && result.safeStatement !== null ? (
        <div className="mt-4">
          <h3 className="text-sm font-medium text-text-main">改写后的安全语句</h3>
          <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded-card border border-border bg-bg-subtle p-3 text-sm text-text-main">
            {result.safeStatement}
          </pre>
          <p className="mt-1 text-[13px] text-text-muted">已按全院统一口径改写，行数上限与部门范围已自动收窄。</p>
        </div>
      ) : null}
    </section>
  );
}
