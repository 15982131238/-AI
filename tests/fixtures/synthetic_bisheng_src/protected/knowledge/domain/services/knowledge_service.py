# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-111363 的服务层
# 归属校验防护形态（本仓合成，代表"上游已修复"的目标形态，供核验脚本正例对照；
# 真实基座当前函数体无任何归属校验，核验脚本对其如实输出"无法静态证明"）。
"""Synthetic knowledge service (not real upstream code)."""


class KnowledgeService:

    @classmethod
    def get_file_bbox(cls, request, login_user, file_id):
        # SYNTHETIC ownership guard: reject cross-tenant / unauthorized reads
        cls.permission_service.ensure_knowledge_read_sync(login_user, file_id)
        file_info = KnowledgeFileDao.select_list([file_id])
        record = file_info[0]
        if not record.bbox_object_name:
            return None
        return {"page": 1, "bbox": [0, 0, 10, 10]}
