/*
 * src/lib/api.test.ts —— 请求出入口层契约测试（派单 K3）：
 * - 唯一端点：POST /ext-api/v1/smart-query/validate，请求体恰为 {"sql": string}；
 * - 线格式 {ok, violations, safe_sql} → 领域模型映射；
 * - 拦截原因技术前缀码剥离；
 * - 状态码 → 固定中文话术（401 登录已失效 / 403 无权访问，两类分别处理，红线 5）。
 * fetch 经 vi.stubGlobal 隔离，不发起真实请求。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  authErrorKind,
  mapStatusToError,
  mapValidateResponse,
  stripViolationCode,
  validateQuery,
} from './api';

const DENIED_TEXT = '您没有使用安全问数的权限，请联系管理员开通';
const UNAUTHENTICATED_TEXT = '登录已失效';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('拦截原因技术前缀码剥离（stripViolationCode）', () => {
  it('剥离半角冒号的 E_ 前缀码，只保留中文原因', () => {
    expect(stripViolationCode('E_SELECT_STAR: 禁止一次取出全部数据列')).toBe('禁止一次取出全部数据列');
    expect(stripViolationCode('E_WRITE_NODE: 禁止修改数据的语句')).toBe('禁止修改数据的语句');
  });

  it('剥离全角冒号变体', () => {
    expect(stripViolationCode('E_PII_COLUMN：禁止引用敏感信息列: 手机号')).toBe('禁止引用敏感信息列: 手机号');
  });

  it('无前缀码或非前缀码形态原样保留', () => {
    expect(stripViolationCode('普通中文原因')).toBe('普通中文原因');
    expect(stripViolationCode('unknown_code: 不是技术前缀码')).toBe('unknown_code: 不是技术前缀码');
    expect(stripViolationCode('')).toBe('');
  });

  it('行首前缀剥离优先：消息内含全角冒号标识符时前缀码不漏显（评审 §7.3 可达输入）', () => {
    expect(stripViolationCode('E_UNAUTHORIZED_TABLE: 访问未授权数据表/视图: tbl：x')).toBe(
      '访问未授权数据表/视图: tbl：x',
    );
  });

  it('混合形态：前缀剥离后保留消息内其余冒号原文', () => {
    expect(stripViolationCode('E_CODE: 文本: 内含：全角')).toBe('文本: 内含：全角');
  });

  it('非 E_ 前缀形态走回退逻辑原样保留（回退路径可达）', () => {
    expect(stripViolationCode('数据源: 不是技术前缀码形态')).toBe('数据源: 不是技术前缀码形态');
  });
});

describe('线格式映射（mapValidateResponse）', () => {
  it('通过态：ok 与改写后安全语句透传', () => {
    const model = mapValidateResponse({ ok: true, violations: [], safe_sql: 'SELECT 1 LIMIT 500' });
    expect(model.ok).toBe(true);
    expect(model.safeStatement).toBe('SELECT 1 LIMIT 500');
    expect(model.reasons).toEqual([]);
  });

  it('拦截态：原因列表逐条剥前缀码，安全语句为空', () => {
    const model = mapValidateResponse({
      ok: false,
      violations: ['E_SELECT_STAR: 禁止一次取出全部数据列', 'E_WRITE_NODE: 禁止修改数据的语句'],
      safe_sql: null,
    });
    expect(model.ok).toBe(false);
    expect(model.safeStatement).toBeNull();
    expect(model.reasons).toEqual(['禁止一次取出全部数据列', '禁止修改数据的语句']);
  });

  it('形态异常防御：ok 非 true 一律按未通过处理', () => {
    expect(mapValidateResponse({ ok: 'yes' as unknown as boolean, violations: [], safe_sql: null }).ok).toBe(false);
  });
});

describe('状态码 → 固定中文话术（mapStatusToError）', () => {
  it('401（未登录）与 403（无权限）区分为两类鉴权错误', () => {
    expect(mapStatusToError(401, null).kind).toBe('unauthenticated');
    expect(mapStatusToError(401, null).message).toBe(UNAUTHENTICATED_TEXT);
    expect(mapStatusToError(403, null).kind).toBe('denied');
    expect(mapStatusToError(403, null).message).toBe(DENIED_TEXT);
    expect(mapStatusToError(401, null).message).not.toBe(mapStatusToError(403, null).message);
  });

  it('authErrorKind 判别两类鉴权错误，其余类别返回 null', () => {
    expect(authErrorKind(mapStatusToError(401, null))).toBe('unauthenticated');
    expect(authErrorKind(mapStatusToError(403, null))).toBe('denied');
    expect(authErrorKind(mapStatusToError(400, null))).toBeNull();
    expect(authErrorKind(new Error('普通错误'))).toBeNull();
  });

  it('400 业务错误取中文说明，缺说明兜底固定话术', () => {
    const withDetail = mapStatusToError(400, { detail: { code: 'E400', message: '请求体必须包含非空语句' } });
    expect(withDetail.message).toBe('请求体必须包含非空语句');
    const fallback = mapStatusToError(400, null);
    expect(fallback.kind).toBe('business');
    expect(fallback.message).toBe('本次校验未能完成，请稍后重试');
  });

  it('其余状态一律服务不可用固定话术', () => {
    expect(mapStatusToError(500, null).message).toBe('服务暂时不可用，请稍后重试');
  });
});

describe('端点契约（validateQuery，fetch 打桩）', () => {
  it('只调用 POST 校验端点，请求体恰为 {"sql": string}', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ ok: true, violations: [], safe_sql: 'SELECT 1' }), { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await validateQuery('SELECT 1');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/ext-api/v1/smart-query/validate');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('include');
    expect(JSON.parse(String(init.body))).toEqual({ sql: 'SELECT 1' });
  });

  it('响应经领域模型映射返回', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({ ok: false, violations: ['E_WRITE_NODE: 禁止修改数据的语句'], safe_sql: null }),
          { status: 200 },
        ),
      ),
    );
    const result = await validateQuery('DELETE FROM t');
    expect(result.ok).toBe(false);
    expect(result.reasons).toEqual(['禁止修改数据的语句']);
  });

  it('非 2xx 走固定中文话术，不透出原始报文', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('raw upstream failure text', { status: 500 })),
    );
    await expect(validateQuery('SELECT 1')).rejects.toMatchObject({
      kind: 'server',
      message: '服务暂时不可用，请稍后重试',
    });
  });

  it('网络异常转固定中文话术', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('network down'); }));
    await expect(validateQuery('SELECT 1')).rejects.toMatchObject({
      kind: 'network',
      message: '网络连接异常，请检查网络后重试',
    });
  });

  it('错误类型可判别（401 → unauthenticated / 403 → denied）', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 401 })));
    const error = await validateQuery('SELECT 1').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).kind).toBe('unauthenticated');

    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 403 })));
    const denied = await validateQuery('SELECT 1').catch((caught: unknown) => caught);
    expect(denied).toBeInstanceOf(ApiError);
    expect((denied as ApiError).kind).toBe('denied');
  });
});
