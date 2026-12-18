from datetime import date

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.proxy_search import search_proxies

router = APIRouter()


class ProxySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(pattern=r"^[0-9]{6}$")
    start_date: date
    end_date: date
    effective_start: date

    @model_validator(mode="after")
    def valid_range(self):
        if not (
            date(1900, 1, 1)
            <= self.start_date
            <= self.effective_start
            <= self.end_date
            <= date(2200, 12, 31)
        ):
            raise ValueError("Expected start_date <= effective_start <= end_date")
        return self


@router.post("/history_proxy_search")
def history_proxy_search(request: ProxySearchRequest):
    return search_proxies(**request.model_dump())
