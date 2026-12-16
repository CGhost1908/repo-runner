"""Discovery endpoints (Good First Issues), kept apart from the run pipeline routes."""
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.services.discovery import DiscoveryError, RateLimitedError, search_good_first_issues
from backend.services.runnability import check_repo

router = APIRouter(prefix="/api/discover")


@router.get("/issues")
async def discover_issues(label: str = "good first issue", language: Optional[str] = None,
                          q: Optional[str] = None, page: int = 1):
    try:
        return await run_in_threadpool(search_good_first_issues, get_settings().workspace_dir,
                                       label, language, q, max(1, min(page, 10)))
    except RateLimitedError as e:
        raise HTTPException(status_code=429, detail={"message": str(e), "retry_after": e.retry_after},
                            headers={"Retry-After": str(e.retry_after)})
    except DiscoveryError as e:
        raise HTTPException(status_code=502, detail=str(e))


class CheckBody(BaseModel):
    full_name: str = Field(max_length=201)
    pushed_at: Optional[str] = Field(default=None, max_length=40)
    size_kb: int = Field(default=0, ge=0)


@router.post("/check")
async def check_runnable(body: CheckBody):
    """Repoyu sig klonlayip algilar: Discover rozetindeki 'tek tikla calisir mi' bilgisi."""
    try:
        return await run_in_threadpool(check_repo, get_settings().workspace_dir,
                                       body.full_name, body.pushed_at, body.size_kb)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
