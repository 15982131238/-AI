/*
 * src/lib/appState.ts —— 校验页状态流转（纯 reducer，供按钮行为级单测覆盖）。
 *
 * 页面状态机（契约 K3）：
 *   idle（初始空态）
 *    ├─ validateStart → validating（校验中，按钮禁用）
 *    │    ├─ validateSuccess(ok=true)  → result（校验通过 + 安全语句）
 *    │    ├─ validateSuccess(ok=false) → result（已拦截 + 原因列表）
 *    │    ├─ validateDenied            → denied（无权访问固定中文提示页，红线 5）
 *    │    └─ validateError             → error（统一中文提示条）
 *    └─ clear → idle（清空输入与结果）
 */

import type { ValidateResult } from './api';

export type AppState =
  | { phase: 'idle' }
  | { phase: 'validating' }
  | { phase: 'result'; result: ValidateResult }
  | { phase: 'denied' }
  | { phase: 'error'; message: string };

export type AppAction =
  | { type: 'validateStart' }
  | { type: 'validateSuccess'; result: ValidateResult }
  | { type: 'validateDenied' }
  | { type: 'validateError'; message: string }
  | { type: 'clear' };

export const initialState: AppState = { phase: 'idle' };

export function appReducer(state: AppState, action: AppAction): AppState {
  switch (action.type) {
    case 'validateStart':
      return { phase: 'validating' };
    case 'validateSuccess':
      return { phase: 'result', result: action.result };
    case 'validateDenied':
      return { phase: 'denied' };
    case 'validateError':
      return { phase: 'error', message: action.message };
    case 'clear':
      return { phase: 'idle' };
    default:
      return state;
  }
}
