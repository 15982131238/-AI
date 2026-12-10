# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-111363 入口形态
# （GET /file_bbox 带登录身份依赖；归属校验在服务层，见同树 knowledge_service.py）。
"""Synthetic knowledge endpoints (not real upstream code)."""

from fastapi import APIRouter, Depends, Query, Request

router = APIRouter(prefix="/knowledge", tags=["Knowledge"])


@router.get("/file_bbox")
def get_file_bbox(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_id: int = Query(description="File UniqueID"),
):
    res = KnowledgeService.get_file_bbox(request, login_user, file_id)
    return {"data": res}
