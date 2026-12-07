"""Discovery endpoints (Good First Issues), kept apart from the run pipeline routes."""
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

from backend.config import get_settings
from backend.services.discovery import DiscoveryError, RateLimitedError, search_good_first_issues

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
