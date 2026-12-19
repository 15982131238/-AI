/*
 * 鉴权失败固定中文提示页（401 未登录 / 403 已登录但无权限）。
 * 两种情形文案不同：登录过期不得被引导去「联系管理员开通」（F3 缺陷修复）。
 * 形态与 ui-spec §4-C 一致：顶栏 + 居中提示 + 返回工作台链接。
 */
import type { AuthFailureKind } from '../lib/api';

export interface AuthNoticeProps {
  /** 鉴权失败种类 */
  kind: AuthFailureKind;
}

/** 401 与 403 两套固定中文文案（不得混用）。 */
export const AUTH_NOTICE: Record<AuthFailureKind, { title: string; description: string }> = {
  unauthenticated: { title: '登录已失效', description: '请返回工作台重新登录后再使用本页面' },
  denied: { title: '无权访问', description: '您没有权限查看此页面，请联系管理员开通' },
};

export default function AuthNotice({ kind }: AuthNoticeProps) {
  const notice = AUTH_NOTICE[kind];
  return (
    <main className="flex flex-1 items-center justify-center bg-bg-canvas" data-testid="auth-notice">
      <div className="text-center">
        <p className="text-lg text-text-main">{notice.title}</p>
        <p className="mt-2 text-sm text-text-muted">{notice.description}</p>
        <a href="/" className="mt-4 inline-block text-sm text-primary hover:underline">
          返回工作台
        </a>
      </div>
    </main>
  );
}
