from __future__ import annotations

from fastapi import APIRouter, Request

from obs_api.schemas import FeedbackRequest, FeedbackResponse

router = APIRouter(prefix="/api/v1", tags=["feedback"])


@router.post("/feedback", response_model=FeedbackResponse, status_code=202, summary="提交坏链/纠错反馈")
async def submit_feedback(payload: FeedbackRequest, request: Request) -> dict:
    container = request.app.state.container
    return await container.feedback_service.submit(
        target_url=payload.target_url,
        kind=payload.kind,
        note=payload.note,
        work_id=payload.work_id,
    )
