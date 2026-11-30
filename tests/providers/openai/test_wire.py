from typing import Any

import pytest

from brstudio.providers.base import Citation, Message, TextRequest
from brstudio.providers.openai.wire import ResponseBody, request_body, to_reply


def _request(*, web_search: bool = False) -> TextRequest:
    return TextRequest(
        model_key="openai_text",
        messages=(Message("system", "Be brief."), Message("user", "Why do rings form?")),
        web_search=web_search,
    )


def _body(output: list[dict[str, Any]], **extra: Any) -> ResponseBody:
    data = {
        "id": "resp_1",
        "object": "response",
        "status": "completed",
        "output": output,
        "usage": {
            "input_tokens": 120,
            "input_tokens_details": {"cached_tokens": 20},
            "output_tokens": 40,
            "output_tokens_details": {"reasoning_tokens": 10},
            "total_tokens": 160,
        },
        **extra,
    }
    return ResponseBody.model_validate(data)


def _message(*parts: dict[str, Any]) -> dict[str, Any]:
    return {"type": "message", "role": "assistant", "status": "completed", "content": list(parts)}


def _text(text: str, *citations: tuple[str, str]) -> dict[str, Any]:
    notes = [
        {"type": "url_citation", "url": url, "title": title, "start_index": 0, "end_index": 1}
        for url, title in citations
    ]
    return {"type": "output_text", "text": text, "annotations": notes, "logprobs": []}


# --- request mapping ---------------------------------------------------------------------


def test_request_body_maps_messages_and_caps_and_never_stores() -> None:
    body = request_body("gpt-x", _request(), max_output_tokens=500, max_web_searches=3)

    assert body == {
        "model": "gpt-x",
        "input": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "Why do rings form?"},
        ],
        "max_output_tokens": 500,
        "store": False,
    }


def test_request_body_adds_the_web_search_tool_with_a_call_cap() -> None:
    body = request_body(
        "gpt-x", _request(web_search=True), max_output_tokens=500, max_web_searches=3
    )

    assert (body["tools"], body["max_tool_calls"]) == ([{"type": "web_search"}], 3)


def test_request_body_adds_the_structured_output_format() -> None:
    text_format = {"type": "json_schema", "name": "dossier", "schema": {}, "strict": True}

    body = request_body(
        "gpt-x", _request(), max_output_tokens=500, max_web_searches=3, text_format=text_format
    )

    assert body["text"] == {"format": text_format}


# --- response parsing --------------------------------------------------------------------


def test_to_reply_joins_the_message_text_and_reads_usage() -> None:
    reply = to_reply(
        _body([{"type": "reasoning", "summary": []}, _message(_text("Ice "), _text("and dust."))])
    )

    assert (reply.text, reply.input_tokens, reply.cached_input_tokens, reply.output_tokens) == (
        "Ice and dust.",
        120,
        20,
        40,
    )
    assert reply.problems() == ()


def test_to_reply_collects_each_cited_url_once_in_order() -> None:
    reply = to_reply(
        _body(
            [
                {"type": "web_search_call", "id": "ws_1", "status": "completed"},
                {"type": "web_search_call", "id": "ws_2", "status": "completed"},
                _message(
                    _text("A", ("https://nasa.gov/a", "A"), ("https://esa.int/b", "B")),
                    _text("C", ("https://nasa.gov/a", "A again")),
                ),
            ]
        )
    )

    assert reply.citation_list() == (
        Citation("https://nasa.gov/a", "A"),
        Citation("https://esa.int/b", "B"),
    )
    assert reply.web_search_calls == 2


def test_to_reply_ignores_fields_it_does_not_use() -> None:
    reply = to_reply(_body([_message(_text("ok"))], brand_new_field={"x": 1}))

    assert reply.text == "ok"


@pytest.mark.parametrize(
    ("output", "extra", "problem"),
    [
        pytest.param(
            [_message({"type": "refusal", "refusal": "I can't help with that."})],
            {},
            "the model refused: I can't help with that.",
            id="refusal",
        ),
        pytest.param(
            [_message(_text('{"topic": "ri'))],
            {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
            "the response is incomplete (max_output_tokens), not completed",
            id="cut-short",
        ),
        pytest.param([], {}, "the response has no text", id="empty"),
    ],
)
def test_reply_problems_say_why_the_answer_is_unusable(
    output: list[dict[str, Any]], extra: dict[str, Any], problem: str
) -> None:
    reply = to_reply(_body(output, **extra))

    assert reply.problems() == (problem,)


def test_to_reply_without_usage_says_so() -> None:
    body = ResponseBody.model_validate(
        {"id": "resp_1", "status": "completed", "output": [_message(_text("ok"))]}
    )

    reply = to_reply(body)

    assert (reply.usage_reported, reply.input_tokens) == (False, 0)
