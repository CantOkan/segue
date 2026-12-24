import logging

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from segue.api.deps import ExistingDep, SessionsDep, SignInsDep, refusals
from segue.api.shapes import ConnectionInfo, SignInAddress, SignInStart
from segue.errors import Unusable
from segue.move.state import refuse_after_clean_up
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


@router.post("/connect/{service}", responses=refusals(409, 422))
def connect(
    service: Service,
    sign_ins: SignInsDep,
    sessions: SessionsDep,
    body: SignInStart | None = None,
) -> SignInAddress:
    # Otherwise Google would keep a new permission that Segue never stores.
    refuse_after_clean_up(sessions)
    keys = body or SignInStart()
    try:
        address = sign_ins.begin(service, keys.client_id, keys.client_secret)
    except InvalidSignInInput as problem:
        raise Unusable(str(problem)) from None
    return SignInAddress(open=address)


# Opened by Spotify and Google, not by the interface.
@router.get("/connect/{service}/callback", include_in_schema=False)
async def callback(
    service: Service,
    sign_ins: SignInsDep,
    existing: ExistingDep,
    state: str = "",
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Only a short code from this app ever goes into the redirect, never text from the service."""
    try:
        await sign_ins.finish(service, state, code, error)
    except SignInProblem as problem:
        return RedirectResponse(f"/setup?problem={problem.code}", status_code=303)
    if service == "youtube":
        existing.forget()  # it may be another account, or the same after a change on YouTube
    return RedirectResponse("/setup", status_code=303)


@router.get("/connections")
def connections(sign_ins: SignInsDep) -> list[ConnectionInfo]:
    return [ConnectionInfo.model_validate(one) for one in sign_ins.connections()]
