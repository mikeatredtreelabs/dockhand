"""The public "request a demo" form (Phase 5 step 5, decision 0024).

Anyone may send it; no sign-in. It is added as the public request desk (dockhand_public),
which can add a request and nothing else: it can't read anyone's request. The database
also takes at most 30 requests an hour from everyone together. A hidden field that people
never see ("website") catches simple bots: if it is filled in, the answer looks the same
but nothing is saved. Nothing is emailed; the owner reads requests from the command line.
"""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dockhand.api.settings import Settings, get_settings
from dockhand.sales.store import add_demo_request

router = APIRouter(prefix="/api")


class DemoRequestIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    company: str = Field(min_length=1, max_length=100)
    warehouses: int = Field(ge=1, le=50)
    message: str = Field(default="", max_length=1000)
    website: str = Field(default="", max_length=200)  # the hidden bot trap


class Received(BaseModel):
    received: bool = True


@router.post("/demo-requests", status_code=202)
def request_demo(
    body: DemoRequestIn, settings: Annotated[Settings, Depends(get_settings)]
) -> Received:
    if body.website:
        return Received()  # a bot filled in the hidden field: say thanks, save nothing
    try:
        with psycopg.connect(settings.public_database_url, connect_timeout=5) as conn:
            add_demo_request(
                conn,
                name=body.name.strip(),
                email=body.email.strip().lower(),
                company=body.company.strip(),
                warehouses=body.warehouses,
                message=body.message.strip(),
            )
    except psycopg.errors.InsufficientPrivilege:
        # The insert policy's limit of 30 an hour
        raise HTTPException(
            status_code=429, detail="We are receiving a lot of requests. Please try later."
        ) from None
    except psycopg.errors.CheckViolation:
        raise HTTPException(status_code=422, detail="Please check the form.") from None
    return Received()
