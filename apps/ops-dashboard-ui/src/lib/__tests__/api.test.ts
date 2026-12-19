/*
 * src/lib/__tests__/api.test.ts —— 审计视图请求层契约测试
 *
 * 覆盖 F3 缺陷修复：401（未登录）与 403（无权限）必须区分为两类鉴权错误，
 * 供页面渲染固定中文提示页（不产生任何 console.error）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuditViewAuthError, AuditViewFetchError, authReasonOfStatus, fetchAuditView } from '../api';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('鉴权状态码映射（authReasonOfStatus）', () => {
  it('401 归为未登录，403 归为无权限，其余状态不属鉴权失败', () => {
    expect(authReasonOfStatus(401)).toBe('unauthenticated');
    expect(authReasonOfStatus(403)).toBe('denied');
    expect(authReasonOfStatus(400)).toBeNull();
    expect(authReasonOfStatus(500)).toBeNull();
  });
});

describe('fetchAuditView 的鉴权失败', () => {
  it('401 抛鉴权类错误（未登录），不抛普通拉取错误', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 401 })));
    const error = await fetchAuditView('v_jty_daily_chat_metrics').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(AuditViewAuthError);
    expect((error as AuditViewAuthError).reason).toBe('unauthenticated');
  });

  it('403 抛鉴权类错误（无权限）', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 403 })));
    const error = await fetchAuditView('v_jty_daily_chat_metrics').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(AuditViewAuthError);
    expect((error as AuditViewAuthError).reason).toBe('denied');
  });

  it('500 等非鉴权状态抛普通拉取错误（控制台排查用）', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 500 })));
    const error = await fetchAuditView('v_jty_daily_chat_metrics').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(AuditViewFetchError);
    expect(error).not.toBeInstanceOf(AuditViewAuthError);
  });
});
