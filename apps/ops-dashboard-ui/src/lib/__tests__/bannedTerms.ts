/**
 * 测试夹具：用户可见面禁用词表与文本提取工具（仅供 *.test.* 使用，不参与打包）。
 *
 * 词表与 scripts/assert_ops_dashboard_ui.py 的 USER_FACING_BANNED_TERMS 逐项一致，
 * 匹配规则一致，由 tests/test_ops_dashboard_ui.py 负责两侧一致性校验；
 * 匹配行为由 bannedTermSamples.json 的同一组样本在两侧分别验证。
 */

/** 用户可见面禁用词（视图名前缀、原始字段名、程序术语、接口路径等） */
export const BANNED_USER_FACING_TERMS: readonly string[] = [
  // ---- 派单最低词表（逐字）----
  'v_jty_',
  'truncated',
  '结果集',
  '截断',
  '接口',
  '窗口',
  '/ext-api/',
  '数据源：',
  'metadata',
  'event_time',
  'target_id',
  'stat_date',
  'dept_id',
  'space_id',
  'JSON',
  // ---- 本方补充（同属程序术语 / 原始口径）----
  '数据源:',
  'HTTP',
  'API',
  'MCP',
  'SQL',
  '视图',
];

type MatchMode = 'ci' | 'word' | 'plain';

/** 由词形推导匹配方式（与断言脚本 _term_mode 同规则）：
 *  - 纯 ASCII 且以下划线结尾 → 前缀子串（v_jty_）；
 *  - 纯 ASCII 且含下划线 → 整词（原始字段名）；
 *  - 纯 ASCII 全大写 → 整词、区分大小写（英文缩写）；
 *  - 其余纯 ASCII 小写词 → 不区分大小写子串；
 *  - 含中文或标点 → 子串。 */
export function termModeOf(term: string): MatchMode {
  if (/^[A-Za-z0-9_]+$/.test(term)) {
    if (term.endsWith('_')) {
      return 'plain';
    }
    if (term.includes('_')) {
      return 'word';
    }
    if (term === term.toUpperCase()) {
      return 'word';
    }
    return 'ci';
  }
  return 'plain';
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function wordRegExp(term: string): RegExp {
  return new RegExp(`(?<![A-Za-z0-9_])${escapeRegExp(term)}(?![A-Za-z0-9_])`);
}

/** 返回文本中出现的全部禁用词（按词表顺序，去重） */
export function findBannedTerms(text: string): string[] {
  const hits: string[] = [];
  for (const term of BANNED_USER_FACING_TERMS) {
    const mode = termModeOf(term);
    const hit = mode === 'ci'
      ? text.toLowerCase().includes(term.toLowerCase())
      : mode === 'word'
        ? wordRegExp(term).test(text)
        : text.includes(term);
    if (hit) {
      hits.push(term);
    }
  }
  return hits;
}

/** 还原静态渲染输出里的 HTML 实体 */
export function decodeEntities(text: string): string {
  return text
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');
}

/** 提取用户可见文本：去标签后的文字 + 用户可见属性值（提示、无障碍名称等） */
export function extractVisibleText(html: string): string {
  const attributeValues = [...html.matchAll(/(?:title|aria-label|alt|placeholder|download)="([^"]*)"/g)]
    .map((matched) => matched[1]);
  const textNodes = html.replace(/<[^>]*>/g, ' ');
  return decodeEntities([textNodes, ...attributeValues].join(' '));
}
