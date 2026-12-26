from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def web_url(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.port == 0
        or "\\" in value
        or any(c.isspace() or ord(c) < 32 for c in value)
    ):
        raise ValueError("Invalid URL")
    return value


URL = Annotated[str, AfterValidator(web_url)]
Short = Annotated[str, Field(max_length=300)]
Day = Annotated[
    str,
    Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    AfterValidator(lambda s: date.fromisoformat(s).isoformat()),
]
Kind = Literal["section", "table", "chart"]
SliceID = Annotated[str, Field(min_length=1, max_length=200)]
ErrorCode = Literal["unsupported", "blocked", "not_found", "internal"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Account(Model):
    username: str = Field(repr=False)
    password: str = Field(repr=False)
    login_url: str = Field(repr=False)
    cookie: str = Field(repr=False)


class Request(Model):
    contract: Literal["agent-search/1"]
    account: Account | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def optional_objects(self):
        for name in ("account", "source"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("Omit unused objects")
        return self


class Source(Model):
    search_url: URL


class Freshness(Model):
    max_age_days: int = Field(gt=0)


class FindRequest(Request):
    query: str
    role: str | None
    freshness: Freshness | None
    source: Source | None = None


class InspectRequest(Request):
    url: URL
    query: str


class OpenRequest(Request):
    url: URL
    slice_id: str


class Result(Model):
    url: URL
    title: str
    date: Day | None
    trust: float = Field(ge=0, le=1)
    why: Short


class FindResponse(Model):
    results: list[Result] = Field(max_length=10)


class Warning(Model):
    code: Literal[
        "login_required", "not_found", "outdated", "injection", "partial", "other"
    ]
    detail: Short


class Slice(Model):
    slice_id: SliceID
    kind: Kind
    title: str
    tokens: int = Field(ge=0)


class InspectResponse(Model):
    outline: list[Slice] = Field(max_length=200)
    warnings: list[Warning]


class OpenResponse(Model):
    slice_id: SliceID
    kind: Kind
    content: str
    date: Day | None
    warnings: list[Warning]


class Error(Model):
    code: ErrorCode
    message: str


class ErrorResponse(Model):
    error: Error


class Failure(Exception):
    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(code)
