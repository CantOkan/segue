"""Objects that API routes take from `app.state`. Later tasks add theirs here."""

from typing import Annotated, cast

from fastapi import Depends, Request

from segue.signin import SignIns


def get_sign_ins(request: Request) -> SignIns:
    return cast(SignIns, request.app.state.sign_ins)


SignInsDep = Annotated[SignIns, Depends(get_sign_ins)]
