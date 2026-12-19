/*
 * src/lib/appState.ts —— 校验页状态流转（纯 reducer，供按钮行为级单测覆盖）。
 *
 * 页面状态机（契约 K3）：
 *   idle（初始空态）
 *    ├─ validateStart → validating（校验中，按钮禁用）
 *    │    ├─ validateSuccess(ok=true)  → result（校验通过 + 安全语句）
 *    │    ├─ validateSuccess(ok=false) → result（已拦截 + 原因列表）
 *    │    ├─ validateDenied            → denied（无权访问固定中文提示页，红线 5）
 *    │    ├─ validateUnauthenticated   → unauthenticated（登录已失效固定中文提示页）
 *    │    └─ validateError             → error（统一中文提示条）
 *    └─ clear → idle（清空输入与结果）
 */

import type { ValidateResult } from './api';

export type AppState =
  | { phase: 'idle' }
  | { phase: 'validating' }
  | { phase: 'result'; result: ValidateResult }
  | { phase: 'denied' }
  | { phase: 'unauthenticated' }
  | { phase: 'error'; message: string };

export type AppAction =
  | { type: 'validateStart' }
  | { type: 'validateSuccess'; result: ValidateResult }
  | { type: 'validateDenied' }
  | { type: 'validateUnauthenticated' }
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
    case 'validateUnauthenticated':
      return { phase: 'unauthenticated' };
    case 'validateError':
      return { phase: 'error', message: action.message };
    case 'clear':
      return { phase: 'idle' };
    default:
      return state;
  }
}

/* ---------------------------------------------------------------------------
 * F7：页面级状态机（输入草稿 + 提示条 + 校验阶段）
 *
 * 背景（Phase 1C 基线既有缺陷，非本分支引入）：
 *   F7a 空输入点「安全校验」出现的「请先输入」提示，在随后得出结论后仍挂在页面顶部，
 *        只有点「清空」或手动关闭才消失；
 *   F7b 得出结论后修改输入框内容，结论区仍显示上一次的结论，与当前输入对不上。
 *
 * 本状态机把「输入变化 → 提示条与结论区如何衔接」收敛为纯函数（行为级单测覆盖）：
 *   draftChanged   输入内容变化
 *                  · 提示条：输入由空变为非空 → 撤下「请先输入」提示；其余保持；
 *                  · 校验阶段：回到初始空态（结论区与业务错误提示一并消失），
 *                    校验中（validating）时保持不变（此时输入框不可编辑）。
 *   validateRequested 发起新一轮校验
 *                  · 输入为空 → 给出「请先输入」提示，不进入校验中；
 *                  · 输入非空 → 先清掉上一轮残留提示，再进入校验中。
 *   noticeClosed   提示条「关闭」按钮：仅撤下提示条，输入与结论不动。
 *   errorDismissed 业务错误条「关闭」按钮（F7c 回归修复）：仅把校验阶段重置为
 *                  初始空态，**输入草稿与提示条状态都不动**（不得连带清空输入）。
 *   clear          「清空」按钮：输入、提示、结论一并回到初始空态（行为不变）。
 *
 * 既有 appReducer / initialState / AppState / AppAction 一律保留且语义不变，
 * 页面状态机在校验阶段上直接复用 appReducer（阶段迁移只有一处真源）。
 * ------------------------------------------------------------------------- */

/** 空输入点「安全校验」时的固定中文提示（用户可见面唯一出处） */
export const EMPTY_INPUT_MESSAGE = '请先输入需要校验的数据查询语句';

export interface PageState {
  /** 输入框当前内容（草稿） */
  draft: string;
  /** 页面顶部提示条文案；null = 不显示提示条 */
  notice: string | null;
  /** 校验阶段（复用既有 appReducer 的状态机） */
  status: AppState;
}

export type PageAction =
  | { type: 'draftChanged'; value: string }
  | { type: 'validateRequested' }
  | { type: 'validateSuccess'; result: ValidateResult }
  | { type: 'validateError'; message: string }
  | { type: 'validateDenied' }
  | { type: 'validateUnauthenticated' }
  | { type: 'noticeClosed' }
  | { type: 'errorDismissed' }
  | { type: 'clear' };

export const initialPageState: PageState = { draft: '', notice: null, status: initialState };

export function pageReducer(state: PageState, action: PageAction): PageState {
  switch (action.type) {
    case 'draftChanged': {
      // F7a：输入由空变为非空 → 撤下「请先输入」提示（其余情形保持原提示不变）
      const notice = action.value.trim().length > 0 ? null : state.notice;
      // F7b：输入变化 → 结论区与业务错误提示回到初始空态；校验中保持不变
      const status =
        state.status.phase === 'validating'
          ? state.status
          : appReducer(state.status, { type: 'clear' });
      return { draft: action.value, notice, status };
    }
    case 'validateRequested': {
      // F7a：发起新一轮校验前先清掉上一轮残留提示；空输入则给出「请先输入」提示
      if (state.draft.trim().length === 0) {
        return { ...state, notice: EMPTY_INPUT_MESSAGE };
      }
      return { ...state, notice: null, status: appReducer(state.status, { type: 'validateStart' }) };
    }
    case 'validateSuccess':
      return { ...state, status: appReducer(state.status, { type: 'validateSuccess', result: action.result }) };
    case 'validateError':
      return { ...state, status: appReducer(state.status, { type: 'validateError', message: action.message }) };
    case 'validateDenied':
      return { ...state, status: appReducer(state.status, { type: 'validateDenied' }) };
    case 'validateUnauthenticated':
      return { ...state, status: appReducer(state.status, { type: 'validateUnauthenticated' }) };
    case 'noticeClosed':
      return { ...state, notice: null };
    case 'errorDismissed':
      // F7c 回归修复：业务错误条「关闭」只把校验阶段重置为初始空态，
      // 输入草稿与提示条状态都不动（Phase 1C 基线行为：关闭错误条保留输入内容）。
      if (state.status.phase !== 'error') {
        return state;
      }
      return { ...state, status: appReducer(state.status, { type: 'clear' }) };
    case 'clear':
      return { draft: '', notice: null, status: appReducer(state.status, { type: 'clear' }) };
    default:
      return state;
  }
}
