import { tokens } from '../theme/tokens';

/**
 * src/components/OpsSelect.tsx —— 统一风格的下拉选择框
 *
 * 全页下拉框一律使用本组件：与按钮共用 .jty-control（高 36px、圆角 6px、14px 字、同一描边），
 * 下拉箭头统一绘制（隐藏各浏览器不一致的系统默认箭头）。
 */

export interface OpsSelectOption<T extends string> {
  value: T;
  label: string;
}

export interface OpsSelectProps<T extends string> {
  id: string;
  value: T;
  options: readonly OpsSelectOption<T>[];
  onChange: (value: T) => void;
  disabled?: boolean;
  testId?: string;
}

export function OpsSelect<T extends string>({ id, value, options, onChange, disabled = false, testId }: OpsSelectProps<T>) {
  return (
    <span className="relative inline-flex">
      <select
        id={id}
        className="jty-control jty-select"
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as T)}
        data-testid={testId}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      <svg
        className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2"
        width="12"
        height="12"
        viewBox="0 0 12 12"
        aria-hidden="true"
        style={{ color: tokens.colors.textMuted }}
      >
        <path
          d="M2.5 4.5 6 8l3.5-3.5"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

export default OpsSelect;
