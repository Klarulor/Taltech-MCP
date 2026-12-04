from contextlib import asynccontextmanager
from hmac import compare_digest
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .core import Course, Event, Grade, InvalidInput, Unavailable
from .entra import EntraVerifier
from .mcp_server import build_mcp
from .service import LINKS, CourseSource, Settings, Student


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings.from_env()
    if config.api_key is not None and (len(config.api_key) < 32 or not config.api_key.isascii()):
        raise ValueError("TALTECH_API_KEY must contain at least 32 ASCII characters")
    if not config.api_key and config.entra is None:
        raise ValueError("Configure TALTECH_API_KEY or approved Entra authorization")
    verifier = EntraVerifier(config.entra) if config.entra is not None else None
    student = Student(config)
    mcp = build_mcp(student)
    mcp.settings.streamable_http_path = "/"
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="TalTech Student Gateway", version="0.1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin is not None:
            return JSONResponse({"detail": "Browser origins are not supported"}, status_code=403)
        if request.url.path != "/healthz":
            auth = request.headers.get("authorization", "")
            accepted = config.api_key is not None and compare_digest(
                auth.encode(), ("Bearer " + config.api_key).encode()
            )
            if not accepted and verifier is not None and auth.startswith("Bearer "):
                accepted = await verifier.accepts(auth[7:])
            if not accepted:
                return JSONResponse(
                    {"detail": "Bearer token required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(Unavailable)
    async def source_error(_: Request, exc: Unavailable):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    @app.exception_handler(InvalidInput)
    async def validation_error(_: Request, exc: InvalidInput):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/healthz")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/v1/sources")
    async def sources() -> dict:
        return student.sources()

    @app.get("/v1/taltech/links")
    async def links() -> dict:
        return LINKS

    @app.get("/v1/{source}/courses", response_model=list[Course])
    async def courses(source: CourseSource) -> list[Course]:
        return await student.courses(source)

    @app.get("/v1/ois/grades", response_model=list[Grade])
    async def grades() -> list[Grade]:
        return student.grades()

    @app.get("/v1/{source}/events", response_model=list[Event])
    async def events(
        source: Literal["moodle", "ois", "taltech"], start: AwareDatetime, end: AwareDatetime
    ) -> list[Event]:
        return await student.events(source, start, end)

    # Mount at /mcp/ so the SDK receives its own root path.
    app.mount("/mcp", mcp_app)
    return app
