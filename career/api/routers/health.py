from fastapi import APIRouter

from career.api.schemas import HealthResponse

router = APIRouter(prefix="/api/health", tags=["系统"])


@router.get("", response_model=HealthResponse, summary="健康检查")
def health() -> HealthResponse:
    return HealthResponse(status="ok")
