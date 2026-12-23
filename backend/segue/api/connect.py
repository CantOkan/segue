import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from segue.api.deps import SignInsDep
from segue.signin import InvalidSignInInput, Service, SignInProblem

router = APIRouter(prefix="/api")


class _HideCallbackQuery(logging.Filter):
    """The callback address carries the code and state; the server's access log must not."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2]
            if "/callback?" in path:
                record.args = (*args[:2], path.split("?", 1)[0] + "?...", *args[3:])
        return True


def hide_callback_queries() -> None:
    """Keep codes and state values out of uvicorn's access log. Safe to call again."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _HideCallbackQuery) for f in access.filters):
        access.addFilter(_HideCallbackQuery())


class ConnectBody(BaseModel):
    client_id: str
    client_secret: str | None = None


@router.post("/connect/{service}")
def connect(service: Service, body: ConnectBody, sign_ins: SignInsDep) -> dict[str, str]:
    try:
        return {"open": sign_ins.begin(service, body.client_id, body.client_secret)}
    except InvalidSignInInput as problem:
        raise HTTPException(422, str(problem)) from None


@router.get("/connect/{service}/callback")
async def callback(
    service: Service,
    sign_ins: SignInsDep,
    state: str = "",
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Only a short code from this app ever goes into the redirect, never text from the service."""
    try:
        await sign_ins.finish(service, state, code, error)
    except SignInProblem as problem:
        return RedirectResponse(f"/setup?problem={problem.code}", status_code=303)
    return RedirectResponse("/setup", status_code=303)


@router.get("/connections")
def connections(sign_ins: SignInsDep) -> list[dict[str, Any]]:
    return sign_ins.connections()
