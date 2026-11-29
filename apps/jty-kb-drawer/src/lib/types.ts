/**
 * src/lib/types.ts —— 前后端共享的数据形态（只消费 JSON，不共享服务端源码）
 *
 * 与契约 C3 / C9 对齐：
 *   - bbox：归一化 0–1000 整数元组 [x1, y1, x2, y2]；
 *   - quote：≤300 字符（C3，由本分支前端保证截断上限）。
 */

/** 归一化 bbox（0–1000 整数元组） */
export type NormalizedBBoxTuple = [number, number, number, number];

/** 知识库资产（团队知识库目录节点） */
export interface KbAsset {
  asset_id: string;
  asset_type: 'document' | 'folder' | 'dataset';
  title: string;
  /** 归属部门（行级隔离展示用） */
  dept_name?: string;
  updated_at: string;
  /** 已同步标记（SSE 绿点） */
  synced?: boolean;
}

/** 引用（角标 + quote + 红框定位） */
export interface Citation {
  /** 角标序号，从 1 开始 */
  index: number;
  /** 来源标题 */
  source_title: string;
  /** 页码（1 起） */
  page_no: number;
  /** 归一化 0–1000 bbox */
  bbox: NormalizedBBoxTuple;
  /** 引用原文（≤300 字符，超长由 truncateQuote 截断） */
  quote: string;
}

/** 抽屉页签 */
export type KbDrawerTab = 'knowledge' | 'pdf' | 'skills';

/** 企业技能（只读浏览/下载） */
export interface SkillSummary {
  skill_id: string;
  name: string;
  version: string;
  description: string;
  /** 桌面端离线包大小描述 */
  package_size?: string;
}
