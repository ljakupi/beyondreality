"""What goes over the wire to OpenAI's Responses API, and the `Reply` the cache keeps.

Read 2026-11-30:
- https://developers.openai.com/api/reference/resources/responses/methods/create
- https://developers.openai.com/api/docs/guides/structured-outputs
- https://developers.openai.com/api/docs/guides/tools-web-search

The response models hold only the fields the adapter uses and ignore the rest, so a field
OpenAI adds never breaks parsing. A `Reply` is the parsed answer: text, refusal, citations and
token usage. It's what the cache stores, so a cache hit never re-parses a vendor response.
"""

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from brstudio.providers.base import Citation, TextRequest

type Body = dict[str, object]

COMPLETED = "completed"


def request_body(
    model_id: str,
    request: TextRequest,
    *,
    max_output_tokens: int,
    max_web_searches: int,
    text_format: Mapping[str, object] | None = None,
) -> Body:
    """The JSON for `POST /v1/responses`. `store: false` keeps the exchange off OpenAI's side."""
    body: Body = {
        "model": model_id,
        "input": [{"role": m.role, "content": m.content} for m in request.messages],
        "max_output_tokens": max_output_tokens,
        "store": False,
    }
    if request.web_search:
        body["tools"] = [{"type": "web_search"}]
        body["max_tool_calls"] = max_web_searches
    if text_format is not None:
        body["text"] = {"format": dict(text_format)}
    return body


class _Vendor(BaseModel):
    """A part of OpenAI's response: unknown fields are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Annotation(_Vendor):
    """A note on output text; `url_citation` ones are the web sources the model cited."""

    type: str
    url: str | None = None
    title: str | None = None


class ContentPart(_Vendor):
    """`output_text` (with annotations) or `refusal`."""

    type: str
    text: str | None = None
    refusal: str | None = None
    annotations: tuple[Annotation, ...] = ()


class OutputItem(_Vendor):
    """One output item: a `message`, a `web_search_call`, `reasoning`, and others."""

    type: str
    content: tuple[ContentPart, ...] = ()


class InputTokensDetails(_Vendor):
    """How many of the input tokens were served from OpenAI's prompt cache."""

    cached_tokens: int = Field(default=0, ge=0)


class Usage(_Vendor):
    """Token counts. Output tokens include reasoning tokens; input includes search content."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    input_tokens_details: InputTokensDetails = InputTokensDetails()


class IncompleteDetails(_Vendor):
    """Why a response stopped early, such as `max_output_tokens`."""

    reason: str | None = None


class ResponseBody(_Vendor):
    """A Response object, as `POST /v1/responses` returns it."""

    id: str
    status: str
    output: tuple[OutputItem, ...] = ()
    usage: Usage | None = None
    incomplete_details: IncompleteDetails | None = None


class CitedSource(BaseModel):
    """A cited web page, as the cache stores it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    title: str | None


class Reply(BaseModel):
    """The parsed answer, as cached: what the adapter returns and what it was charged for."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    response_id: str
    status: str
    incomplete_reason: str | None
    text: str
    refusal: str | None
    citations: tuple[CitedSource, ...]
    usage_reported: bool  # False: the counts below are 0 and the call is costed at its estimate
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    web_search_calls: int = Field(ge=0)

    def citation_list(self) -> tuple[Citation, ...]:
        """The citations as the capability protocol states them."""
        return tuple(Citation(c.url, c.title) for c in self.citations)

    def problems(self) -> tuple[str, ...]:
        """Why the text can't be used as an answer, or () when it can."""
        found: list[str] = []
        if self.status != COMPLETED:
            reason = f" ({self.incomplete_reason})" if self.incomplete_reason else ""
            found.append(f"the response is {self.status}{reason}, not {COMPLETED}")
        if self.refusal is not None:
            found.append(f"the model refused: {self.refusal}")
        if not found and not self.text.strip():
            found.append("the response has no text")
        return tuple(found)


def to_reply(body: ResponseBody) -> Reply:
    """The answer in `body`: its message text joined, citations de-duplicated, usage counted."""
    parts = [part for item in body.output if item.type == "message" for part in item.content]
    refusals = [p.refusal for p in parts if p.type == "refusal" and p.refusal is not None]
    citations: dict[str, CitedSource] = {}
    for part in parts:
        for note in part.annotations:
            if note.type == "url_citation" and note.url and note.url not in citations:
                citations[note.url] = CitedSource(url=note.url, title=note.title)
    usage = body.usage or Usage(input_tokens=0, output_tokens=0)
    return Reply(
        response_id=body.id,
        status=body.status,
        incomplete_reason=body.incomplete_details.reason if body.incomplete_details else None,
        text="".join(p.text or "" for p in parts if p.type == "output_text"),
        refusal="\n".join(refusals) if refusals else None,
        citations=tuple(citations.values()),
        usage_reported=body.usage is not None,
        input_tokens=usage.input_tokens,
        cached_input_tokens=min(usage.input_tokens_details.cached_tokens, usage.input_tokens),
        output_tokens=usage.output_tokens,
        web_search_calls=sum(1 for item in body.output if item.type == "web_search_call"),
    )
