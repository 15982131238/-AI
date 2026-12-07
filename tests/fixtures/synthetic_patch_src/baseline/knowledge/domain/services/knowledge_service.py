# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-111363 的「缺陷形态」
# 基线（服务层 get_file_bbox 无任何归属/授权校验），专供补丁工具（K4/K5b）闭环
# 自测：未打合成补丁时核验脚本必失败（2/3），打补丁后必通过（3/3）。
# 全部内容为本仓合成，不含上游原文整段复制；位于 tests/fixtures/synthetic_*
# 属 gitleaks allowlist 覆盖范围（CLAUDE.md 第 5 节）。
# 布局说明：本目录镜像基座包内结构（src/backend/bisheng 之下）；不得出现名为
# bisheng 的路径段——.gitignore 的 `bisheng/` 规则在任意层级生效，否则夹具不入库。
"""Synthetic knowledge service (not real upstream code)."""


class KnowledgeService:

    @classmethod
    def get_file_bbox(cls, request, login_user, file_id):
        file_info = KnowledgeFileDao.select_list([file_id])
        record = file_info[0]
        if not record.bbox_object_name:
            return None
        return {"page": 1, "bbox": [0, 0, 10, 10], "synthetic": True}
