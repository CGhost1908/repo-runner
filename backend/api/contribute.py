"""Contribution flow endpoints: fork + workspace, PR preview, confirmed PR submission."""
import re

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from backend.config import get_settings
from backend.services.contribution import (
    ContributionAuthError, ContributionError, ContributionNotFound, ContributionValidationError,
    build_pr_preview, list_contributions, open_contribution_folder, start_contribution,
    submit_pull_request,
)

router = APIRouter(prefix="/api/contribute")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


def _is_valid_name(value: str) -> bool:
    """Return True if value is a valid GitHub owner/repo name and not a dot traversal."""
    return bool(_NAME_RE.match(value)) and value not in {".", ".."}


class StartBody(BaseModel):
    owner: str
    repo: str
    issue_number: int
    issue_title: str


class PrBody(BaseModel):
    title: str
    body: str = ""
    confirmed: bool = False
    confirmed_unverified: bool = False


def _http(e: ContributionError) -> HTTPException:
    if isinstance(e, ContributionAuthError):
        code = 401
    elif isinstance(e, ContributionNotFound):
        code = 404
    elif isinstance(e, ContributionValidationError):
        code = 400
    else:
        code = 502
    return HTTPException(status_code=code, detail=str(e))


@router.get("")
async def contributions():
    """Kayitli katkilar: sayfa yenilense ya da sunucu yeniden baslasa da arayuz kaldigi adimi bulur."""
    return await run_in_threadpool(list_contributions)


@router.post("/start")
async def start(body: StartBody):
    if not _is_valid_name(body.owner) or not _is_valid_name(body.repo):
        raise HTTPException(status_code=400, detail="Geçersiz owner ya da repo adı")
    try:
        return await run_in_threadpool(start_contribution, body.owner, body.repo,
                                       body.issue_number, body.issue_title,
                                       get_settings().workspace_dir)
    except ContributionError as e:
        raise _http(e)


@router.get("/{id}/preview")
async def preview(id: str):
    try:
        return await run_in_threadpool(build_pr_preview, id)
    except ContributionError as e:
        raise _http(e)


@router.post("/{id}/pr")
async def open_pr(id: str, body: PrBody):
    try:
        return await run_in_threadpool(submit_pull_request, id, body.title, body.body,
                                       body.confirmed, confirmed_unverified=body.confirmed_unverified)
    except ContributionError as e:
        raise _http(e)


@router.post("/{id}/open")
async def open_folder(id: str):
    try:
        return await run_in_threadpool(open_contribution_folder, id, get_settings().workspace_dir)
    except ContributionError as e:
        raise _http(e)
