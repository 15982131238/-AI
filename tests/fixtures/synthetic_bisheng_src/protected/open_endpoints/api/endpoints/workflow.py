# 合成基座源码（SYNTHETIC / 非真实上游代码）：对应 CVE-2026-135211 OpenAPI 端点
# 形态（open_api_scope 作用域 + OpenAPI 主体 + require_business_action 业务鉴权）。
"""Synthetic open endpoints for workflow (not real upstream code)."""

from fastapi import APIRouter, Body
from uuid import UUID

router = APIRouter(prefix='/workflow', tags=['OpenAPI', 'Workflow'])


@router.post('/invoke')
@open_api_scope("workflow:invoke", session=True)
async def invoke_workflow(body: OpenWorkflowInvokeRequest):
    login_user = get_open_api_operator()
    workflow_id = body.workflow_id.hex
    await require_business_action(
        login_user,
        resource_type="workflow",
        resource_id=workflow_id,
        action="use",
    )
    invocation = await PublishedWorkflowService.prepare_invocation(
        workflow_id=workflow_id,
        operator_user_id=login_user.user_id,
        user_input=body.input,
    )
    return {"session_id": invocation.session_id}


@router.post('/stop')
@open_api_scope("workflow:invoke", session=True)
async def stop_workflow(workflow_id: UUID = Body(..., description='Workflow UniqueID'),
                        session_id: str = Body(description='SessionsID')):
    login_user = await get_open_api_operator_async()
    await PublishedWorkflowService.stop(
        workflow_id=workflow_id.hex,
        session_id=session_id,
        operator_user_id=login_user.user_id,
    )
    return {}
