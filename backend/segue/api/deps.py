"""Objects that API routes take from `app.state`. Later tasks add theirs here."""

from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from segue.reading import LibraryReading
from segue.signin import SignIns


def get_sign_ins(request: Request) -> SignIns:
    return cast(SignIns, request.app.state.sign_ins)


SignInsDep = Annotated[SignIns, Depends(get_sign_ins)]


def get_sessions(request: Request) -> sessionmaker[Session]:
    return cast(sessionmaker[Session], request.app.state.sessions)


def get_reading(request: Request) -> LibraryReading:
    return cast(LibraryReading, request.app.state.reading)


SessionsDep = Annotated[sessionmaker[Session], Depends(get_sessions)]
ReadingDep = Annotated[LibraryReading, Depends(get_reading)]
