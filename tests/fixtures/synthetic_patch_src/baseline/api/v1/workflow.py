# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-135211 内部端点形态
# （run_once 登录依赖 / WS 握手身份 / report/callback 编辑会话归属保护）。
"""Synthetic workflow endpoints (not real upstream code)."""

from fastapi import APIRouter, Body, Depends, Request

router = APIRouter(prefix="/workflow", tags=["Workflow"])


@router.post("/run_once", status_code=200)
async def run_once(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    node_input: dict | None = None,
    workflow_id: str = Body(..., description="The WorkflowID"),
):
    """Single node operation (SYNTHETIC)."""
    result = await WorkFlowService.run_once(login_user, node_input, workflow_id)
    return {"data": result}


@router.websocket("/chat/{workflow_id}")
async def workflow_ws(
    *,
    workflow_id: str,
    websocket: WebSocket,
    login_user: UserPayload = Depends(UserPayload.get_login_user_from_ws),
):
    try:
        await require_business_action(
            login_user,
            resource_type="workflow",
            resource_id=workflow_id,
            action="use",
        )
        await chat_manager.dispatch_client(websocket, workflow_id, login_user)
    except UnAuthorizedError:
        await websocket.close(code=1008, reason="No permission to use this app")


@router.post("/report/callback", status_code=200)
async def upload_report_file(request: Request, data: dict = Body(...)):
    """SYNTHETIC office callback: no user identity is carried, so the callback
    is accepted only for an editor session opened by someone with edit rights."""
    status = data.get("status")
    file_url = data.get("url")
    key = data.get("key")
    if status not in {2, 6}:
        return {"error": 0}
    session = await report_template.aget_edit_session(key)
    if not session:
        return {"error": 1}
    if not session.get("can_edit"):
        return {"error": 1}
    content = await afetch_office_document(file_url)
    return {"error": 0 if content else 1}
