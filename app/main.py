from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session

from .database import create_tables, engine
from .dependencies import OwnerDep, SessionDep
from .library import sync_library
from .routers import exercises, profile, stats, weights, workouts
from .workspace import COOKIE, COOKIE_MAX_AGE, legacy, new_token, owner_for, touch, valid_token

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    legacy["checked"] = False
    with Session(engine) as session:
        sync_library(session)
    yield


app = FastAPI(
    title="FitHelper API",
    description="Track workouts, body weight and progress. The web dashboard uses this same API.",
    version="2.1.0",
    lifespan=lifespan,
)

# Strict browser rules for every page. Only the API docs (/docs, /redoc)
# load their scripts from a CDN, so they get FastAPI's defaults instead.
CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@app.middleware("http")
async def workspace_and_security_headers(request: Request, call_next):
    """Give each browser its own private workspace and add security headers."""
    token = request.cookies.get(COOKIE)
    is_new = not valid_token(token)
    if is_new:
        token = new_token()
    request.state.owner = owner_for(token)

    response = await call_next(request)

    if is_new:
        response.set_cookie(
            COOKIE,
            token,
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
        )
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if not request.url.path.startswith(("/docs", "/redoc")):
        response.headers.setdefault("Content-Security-Policy", CSP)
    if request.url.scheme == "https":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


for router in (profile.router, workouts.router, weights.router, stats.router, exercises.router):
    app.include_router(router)


@app.get("/api/health", tags=["meta"])
def health():
    return {"status": "ok"}


@app.post("/api/demo", tags=["meta"], status_code=201)
def load_demo_data(session: SessionDep, owner: OwnerDep):
    """Replace your own data with example data, so you can try the dashboard."""
    from .seed import seed

    touch(session, owner)
    seed(session, owner=owner)
    return {"status": "demo data loaded"}


class StaticFilesNoCache(StaticFiles):
    # Browsers must check for a newer file, so an update never mixes old CSS with new HTML.
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", StaticFilesNoCache(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
