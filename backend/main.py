"""FastAPI application entry point."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
import requests
from starlette.staticfiles import StaticFiles

from api import agent_routes, import_routes, routes
from api.guards import get_fund_data_for_http, handle_domain_error
from core.domain import DomainError

_original_request = requests.Session.request


def _patched_request(self, method, url, *args, **kwargs):
    kwargs.setdefault("timeout", 10)
    return _original_request(self, method, url, *args, **kwargs)


requests.Session.request = _patched_request

app = FastAPI()
app.add_exception_handler(DomainError, handle_domain_error)
app.add_middleware(
    CORSMiddleware,
    allow_origins=agent_routes.LOCAL_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

routes.get_fund_data = get_fund_data_for_http
for router in (routes.router, agent_routes.router, import_routes.router):
    app.include_router(router, prefix="/api")

static_directory = Path(__file__).resolve().parent / "static"
if static_directory.is_dir():
    app.mount("/", StaticFiles(directory=static_directory, html=True), name="static")
else:

    @app.get("/", response_class=HTMLResponse)
    async def development_root():
        return "<html><body>Quant Compass API is running in research_only mode.</body></html>"
