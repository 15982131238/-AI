/*
 * 校验输入区：语句输入框 + 「安全校验」「清空」两个按钮（契约 K3 按钮清单）。
 * 受控展示组件：值与回调全部由页面注入，行为流转由 appState 纯 reducer 单测覆盖。
 *
 * 占位示例（F4 缺陷修复）：本页只做 SQL 安全校验，不提供自然语言提问入口，
 * 故占位示例必须是一条**能通过门禁的合法查询语句**（原为自然语言句子，照抄必被拦截）。
 * 该示例按后端口径含视图名与列名，属被裁决的定点豁免载体（断言脚本逐字锁定）。
 */
const STATEMENT_PLACEHOLDER_EXAMPLE =
  '例如：SELECT dept_id, COUNT(*) AS cnt FROM v_jty_contract_summary GROUP BY dept_id';

interface QueryPanelProps {
  value: string;
  busy: boolean;
  onChange: (value: string) => void;
  onValidate: () => void;
  onClear: () => void;
}

export default function QueryPanel({ value, busy, onChange, onValidate, onClear }: QueryPanelProps) {
  return (
    <section className="rounded-card border border-border bg-bg-canvas p-5">
      <label htmlFor="statement-input" className="block text-base font-semibold text-text-main">
        数据查询语句
      </label>
      <p className="mt-1 text-[13px] text-text-muted">
        请输入需要校验的查询语句，点击「安全校验」后立即给出结论，不会执行查询。
      </p>
      <textarea
        id="statement-input"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        rows={6}
        disabled={busy}
        placeholder={STATEMENT_PLACEHOLDER_EXAMPLE}
        className="mt-3 w-full resize-none rounded-card border border-border bg-bg-canvas p-3 text-sm text-text-main outline-none focus:border-primary"
      />
      <div className="mt-3 flex items-center gap-3">
        <button
          type="button"
          onClick={onValidate}
          disabled={busy}
          className="rounded-card bg-primary px-5 py-2 text-sm font-medium text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:bg-text-muted"
        >
          {busy ? '正在校验…' : '安全校验'}
        </button>
        <button
          type="button"
          onClick={onClear}
          disabled={busy}
          className="rounded-card border border-border bg-bg-canvas px-5 py-2 text-sm text-text-main hover:border-primary hover:text-primary disabled:cursor-not-allowed disabled:text-text-muted"
        >
          清空
        </button>
      </div>
    </section>
  );
}
