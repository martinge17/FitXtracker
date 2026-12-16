import asyncio
import base64
import logging
import os
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

logger = logging.getLogger("uvicorn.error.fitxtracker")


class Slot(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    startTime: str
    endTime: str
    percentage: int = Field(ge=0, le=100)


class TodaySlot(Slot):
    current: bool


class HistoricWeek(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    days: dict[str, list[Slot]]


class Studio(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    name: str
    id: int


class StudioEntry(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    name: str
    magiclineId: int


class StudiosPage(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    content: list[StudioEntry]


class CheckIn(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    date: str
    checkinTime: str
    checkoutTime: str
    studioName: str


class EarliestDate(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    value: str


def studio_context(studio: str) -> str:
    return "/studio/" + base64.b64encode(f"fitx:{studio}".encode()).decode()


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(
        base_url="https://mein.fitx.de",
        timeout=15,
        follow_redirects=False,
        headers={
            "Accept": "application/json",
            "content-type": "application/json",
            "x-nox-client-type": "WEB",
            "x-nox-web-context": "",
            "x-public-facility-group": "FITXDE-7B7DAC63E1744DE797245D6E314CD8F6",
            "x-tenant": "fitx",
            "Cache-Control": "no-cache",
        },
    ) as client:
        app.state.fitx_client = client
        app.state.session = None
        app.state.session_lock = asyncio.Lock()
        yield


app = FastAPI(title="FitX Tracker", lifespan=lifespan)


@app.get("/health", summary="Process liveness; does not contact FitX")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def env_secret(name: str) -> str:
    # Docker secrets convention: FITX_USERNAME_FILE points to a file holding the value.
    file_path = os.environ.get(f"{name}_FILE")
    if file_path:
        try:
            with open(file_path, encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError:
            raise HTTPException(503, f"{name}_FILE is set but its file is not readable.") from None
    return os.environ.get(name, "")


def valid_session(session: str) -> bool:
    return bool(session) and not any(
        ord(char) < 33 or ord(char) > 126 or char in ';,"\\' for char in session
    )


async def login(client: httpx.AsyncClient, username: str, password: str) -> str:
    if not username or not password:
        raise HTTPException(503, "Set FITX_USERNAME and FITX_PASSWORD, or FITX_SESSION.")
    logger.info("Logging in to FitX")
    response = await client.post(
        "https://mein.fitx.de/login",
        auth=httpx.BasicAuth(username, password),
        json={"username": username, "password": password},
        headers={
            "Origin": "https://mein.fitx.de",
            "x-ms-web-context": "",
            "Cookie": "",
        },
    )
    if response.status_code in (401, 403) or response.is_redirect:
        raise HTTPException(502, "FitX login rejected; check FITX_USERNAME and FITX_PASSWORD.")
    response.raise_for_status()
    try:
        session = response.cookies.get("SESSION", "")
    except httpx.CookieConflict:
        raise HTTPException(502, "FitX login returned ambiguous SESSION cookies.") from None
    if not valid_session(session):
        raise HTTPException(502, "FitX login did not return a valid SESSION cookie.")
    logger.info("FitX login succeeded")
    return session


async def authed_get(request: Request, url: str, headers: dict[str, str]) -> httpx.Response:
    state = request.app.state
    # Serialize cookie updates so simultaneous requests share a single login.
    async with state.session_lock:
        session = state.session or env_secret("FITX_SESSION").strip()
        if session and not valid_session(session):
            raise HTTPException(503, "FITX_SESSION contains invalid cookie characters.")
        username = env_secret("FITX_USERNAME").strip()
        password = env_secret("FITX_PASSWORD")
        for attempt in range(2):
            if not session:
                session = await login(state.fitx_client, username, password)
                state.session = session
            response = await state.fitx_client.get(
                url, headers={"Cookie": f"SESSION={session}", **headers}
            )
            if response.status_code not in (401, 403) and not response.is_redirect:
                break
            state.session = None
            logger.warning("FitX session rejected (HTTP %s)", response.status_code)
            if attempt or not (username and password):
                break
            logger.info("Renewing FitX session and retrying once")
            session = ""
        response.raise_for_status()
        return response


async def fetch_upstream(request: Request, url: str, schema, headers: dict[str, str] | None = None):
    try:
        response = await authed_get(request, url, headers or {})
    except HTTPException as exc:
        logger.warning("FitX request failed: %s (HTTP %s; %s)", url, exc.status_code, exc.detail)
        raise
    except httpx.TimeoutException:
        logger.warning("FitX request timed out: %s", url)
        raise HTTPException(504, "FitX request timed out.") from None
    except httpx.HTTPStatusError as exc:
        logger.warning("FitX upstream error: %s (HTTP %s)", url, exc.response.status_code)
        if exc.response.status_code in (401, 403) or exc.response.is_redirect:
            raise HTTPException(
                502, "FitX rejected the session; check credentials or update FITX_SESSION."
            ) from None
        raise HTTPException(502, "FitX returned an unsuccessful response.") from None
    except httpx.RequestError as exc:
        logger.warning("FitX network error: %s (%s)", url, type(exc).__name__)
        raise HTTPException(502, "Could not reach FitX.") from None

    try:
        return TypeAdapter(schema).validate_json(response.content)
    except ValidationError:
        logger.warning("FitX returned invalid data: %s", url)
        raise HTTPException(502, "FitX returned invalid data.") from None


async def fetch_utilization(request: Request, path: str, schema, studio: int):
    return await fetch_upstream(
        request,
        f"/nox/v1/studios/{studio}/utilization/v2/{path}",
        schema,
        {"x-ms-web-context": studio_context(str(studio))},
    )


@app.get("/studios/{studio}/utilization/today", response_model=list[TodaySlot])
async def studio_today(request: Request, studio: int):
    return await fetch_utilization(request, "today", list[TodaySlot], studio)


@app.get("/studios/{studio}/utilization/historic/week", response_model=HistoricWeek)
async def studio_historic_week(request: Request, studio: int):
    return await fetch_utilization(request, "historic/week", HistoricWeek, studio)


@app.get("/studios", response_model=list[Studio], summary="List FitX studios as name and ID")
async def studios(request: Request):
    page = await fetch_upstream(
        request, "/studio-api/v1/public/studios/forwhitelabelportal", StudiosPage
    )
    return [Studio(name=entry.name, id=entry.magiclineId) for entry in page.content]


@app.get("/checkin/history/earliest-date", response_model=EarliestDate,
         summary="Oldest date accepted by the check-in history report")
async def earliest_checkin_date(request: Request):
    return await fetch_upstream(
        request, "/nox/v1/studios/checkin/history/earliest-possible-date", EarliestDate
    )


@app.get("/checkin/history", response_model=list[CheckIn],
         summary="Account check-in history for a date range")
async def checkin_history(request: Request,
                          from_: Annotated[date, Query(alias="from")],
                          to: Annotated[date, Query()]):
    if to < from_:
        raise HTTPException(422, "'to' must not be before 'from'.")
    return await fetch_upstream(
        request,
        f"/nox/v1/studios/checkin/history/report?from={from_.isoformat()}&to={to.isoformat()}",
        list[CheckIn],
    )
