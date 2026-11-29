import requests
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from starlette.staticfiles import StaticFiles

from api import routes
from api.error_handlers import get_fund_data_for_http, handle_domain_error
from core.errors import DomainError

# Set a default timeout for all requests globally to prevent hanging
# This specifically addresses the user's request to "reduce timeout"
_original_request = requests.Session.request


def _patched_request(self, method, url, *args, **kwargs):
    if "timeout" not in kwargs:
        kwargs["timeout"] = 10  # 10 seconds timeout
    return _original_request(self, method, url, *args, **kwargs)


requests.Session.request = _patched_request

app = FastAPI()
app.add_exception_handler(DomainError, handle_domain_error)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8666",
        "http://localhost:8666",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Supply the HTTP-facing data reader before the routes catch provider failures.
routes.get_fund_data = get_fund_data_for_http
app.include_router(routes.router, prefix="/api")
static_directory = Path(__file__).resolve().parent / "static"
if static_directory.is_dir():
    app.mount("/", StaticFiles(directory=static_directory, html=True), name="static")
else:

    @app.get("/", response_class=HTMLResponse)
    async def development_root():
        return "<html><body>Quant Compass API is running in research_only mode.</body></html>"
