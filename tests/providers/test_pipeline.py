import random
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from brstudio.config.models import Provider
from brstudio.db.models import CostSource, ProviderCallStatus
from brstudio.errors import (
    BudgetExceededError,
    ProviderJobFailedError,
    ProviderPollTimeoutError,
    ProviderRequestError,
    ProviderServerError,
    ProviderTimeoutError,
)
from brstudio.providers.cache import ResponseCache
from brstudio.providers.calls import CallOutcome, CallSpec
from brstudio.providers.jobs import PollPolicy
from brstudio.providers.pipeline import CallPipeline
from brstudio.providers.request_hash import request_hash
from brstudio.providers.retry import RetryingSender, RetryPolicy
from tests.fakes.call_ledger import InMemoryCallLedger, Row
from tests.fakes.clock import FakeClock

PRODUCTION = 7
URL = "https://api.example.test/v1/generate"


class Vendor:
    """A MockTransport vendor: answers each request with the next scripted response."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Adapter:
    """A minimal adapter: a sync call and an async job, both through a RetryingSender."""

    def __init__(self, vendor: Vendor, clock: FakeClock) -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(vendor))
        self.sender = RetryingSender(
            client,
            provider=Provider.OPENAI,
            clock=clock,
            policy=RetryPolicy(max_attempts=3),
            rng=random.Random(1),
        )

    async def call(self) -> CallOutcome:
        response = await self.sender.send(httpx.Request("POST", URL, json={"q": "rings"}))
        body = response.json()
        cost = body.get("cost")
        return CallOutcome(body["answer"], None if cost is None else Decimal(cost))


class Job:
    """An AsyncJob over the fake vendor that checks the ledger before every poll."""

    def __init__(self, adapter: Adapter, ledger: InMemoryCallLedger) -> None:
        self.adapter = adapter
        self.ledger = ledger
        self.submitted = 0
        self.ids_seen_at_poll: list[str | None] = []

    async def submit(self) -> str:
        self.submitted += 1
        response = await self.adapter.sender.send(httpx.Request("POST", URL))
        job_id: str = response.json()["id"]
        return job_id

    async def poll(self, job_id: str) -> CallOutcome | None:
        self.ids_seen_at_poll.append(_only_row(self.ledger).job_id)
        response = await self.adapter.sender.send(httpx.Request("GET", f"{URL}/{job_id}"))
        body = response.json()
        if body["state"] == "running":
            return None
        if body["state"] == "failed":
            raise ProviderJobFailedError("render failed", provider="openai", job_id=job_id)
        return CallOutcome(body["answer"])


def _spec(estimate: str = "0.50") -> CallSpec:
    return CallSpec(
        provider=Provider.OPENAI,
        model="model-test",
        params={"prompt": "rings"},
        estimate_usd=Decimal(estimate),
        production_id=PRODUCTION,
    )


def _hash(spec: CallSpec) -> str:
    return request_hash(provider=spec.provider, model=spec.model, params=spec.params)


def _only_row(ledger: InMemoryCallLedger) -> Row:
    [row] = ledger.rows.values()
    return row


def _setup(
    tmp_path: Path, *answers: httpx.Response | Exception, budget: str = "20"
) -> tuple[CallPipeline, Vendor, Adapter, InMemoryCallLedger, ResponseCache]:
    clock, vendor = FakeClock(), Vendor(*answers)
    ledger = InMemoryCallLedger(budgets={PRODUCTION: Decimal(budget)})
    cache = ResponseCache(tmp_path / "_cache")
    policy = PollPolicy(first_interval_s=1.0, max_interval_s=1.0, deadline_s=5.0)
    pipeline = CallPipeline(cache=cache, ledger=ledger, clock=clock, poll_policy=policy)
    return pipeline, vendor, Adapter(vendor, clock), ledger, cache


def _ok(answer: object = "hi", cost: str | None = None) -> httpx.Response:
    body: dict[str, object] = {"answer": answer}
    if cost is not None:
        body["cost"] = cost
    return httpx.Response(200, json=body)


# --- cache and budget come before any HTTP call -------------------------------------


async def test_pipeline_cache_hit_makes_no_http_call(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, cache = _setup(tmp_path, _ok())
    cache.put_json(_hash(_spec()), "from cache")

    result = await pipeline.run(_spec(), adapter.call)

    assert (result.response, result.receipt.cached, result.receipt.cost_usd) == (
        "from cache",
        True,
        Decimal(0),
    )
    assert (vendor.requests, ledger.rows) == ([], {})


async def test_pipeline_cache_hit_is_free_even_when_the_production_is_paused(
    tmp_path: Path,
) -> None:
    pipeline, vendor, adapter, _, cache = _setup(tmp_path, _ok(), budget="0")
    cache.put_json(_hash(_spec()), "from cache")

    result = await pipeline.run(_spec(), adapter.call)

    assert result.receipt.cached
    assert vendor.requests == []


async def test_pipeline_budget_check_blocks_before_any_http_call(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, _ = _setup(tmp_path, _ok(), budget="0.40")

    with pytest.raises(BudgetExceededError):
        await pipeline.run(_spec("0.50"), adapter.call)

    assert (vendor.requests, ledger.rows) == ([], {})


async def test_pipeline_budget_check_blocks_a_job_before_submitting(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, _ = _setup(tmp_path, budget="0.40")

    with pytest.raises(BudgetExceededError):
        await pipeline.run_job(_spec("0.50"), Job(adapter, ledger))

    assert vendor.requests == []


# --- one ledger row per real call -----------------------------------------------------


async def test_pipeline_records_one_row_with_the_reported_cost(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, _ok(cost="0.31"))

    result = await pipeline.run(_spec(), adapter.call)

    row = _only_row(ledger)
    assert (row.status, row.cost_usd, row.cost_source) == (
        ProviderCallStatus.SUCCEEDED,
        Decimal("0.31"),
        CostSource.REPORTED,
    )
    assert (result.receipt.cost_usd, result.receipt.cost_source, result.receipt.call_id) == (
        Decimal("0.31"),
        CostSource.REPORTED,
        1,
    )


async def test_pipeline_records_the_estimate_when_no_cost_is_reported(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, _ok())

    await pipeline.run(_spec("0.50"), adapter.call)

    row = _only_row(ledger)
    assert (row.cost_usd, row.cost_source) == (Decimal("0.50"), CostSource.ESTIMATE)


async def test_pipeline_retried_call_still_writes_one_row(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, _ = _setup(
        tmp_path, httpx.Response(429, headers={"Retry-After": "1"}), _ok()
    )

    await pipeline.run(_spec(), adapter.call)

    assert (len(vendor.requests), len(ledger.rows)) == (2, 1)


async def test_pipeline_writes_the_cache_so_a_rerun_pays_nothing(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, _ = _setup(tmp_path, _ok("fresh"))

    first = await pipeline.run(_spec(), adapter.call)
    second = await pipeline.run(_spec(), adapter.call)

    assert (first.receipt.cached, second.receipt.cached, second.response) == (False, True, "fresh")
    assert (len(vendor.requests), len(ledger.rows)) == (1, 1)


# --- failures --------------------------------------------------------------------------


async def test_pipeline_records_a_rejected_call_as_failed_at_no_cost(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, cache = _setup(tmp_path, httpx.Response(400))

    with pytest.raises(ProviderRequestError):
        await pipeline.run(_spec(), adapter.call)

    row = _only_row(ledger)
    assert (row.status, row.cost_usd, len(vendor.requests)) == (
        ProviderCallStatus.FAILED,
        Decimal(0),
        1,
    )
    assert row.error is not None
    assert row.error.startswith("ProviderRequestError")
    assert cache.get_json(_hash(_spec())) is None


async def test_pipeline_keeps_the_estimate_when_a_call_got_no_answer(tmp_path: Path) -> None:
    timeouts = [httpx.ReadTimeout("slow")] * 3
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, *timeouts)

    with pytest.raises(ProviderTimeoutError):
        await pipeline.run(_spec("0.50"), adapter.call)

    row = _only_row(ledger)
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.50"))


async def test_pipeline_keeps_the_estimate_when_the_adapter_fails(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, httpx.Response(200, json={}))

    with pytest.raises(KeyError):
        await pipeline.run(_spec("0.50"), adapter.call)

    row = _only_row(ledger)
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.50"))


# --- async jobs ------------------------------------------------------------------------


def _job_answers(*states: str) -> list[httpx.Response]:
    polls = [httpx.Response(200, json={"state": state, "answer": "clip.mp4"}) for state in states]
    return [httpx.Response(200, json={"id": "job-1"}), *polls]


async def test_pipeline_job_id_is_recorded_before_the_first_poll(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, *_job_answers("running", "done"))
    job = Job(adapter, ledger)

    result = await pipeline.run_job(_spec(), job)

    assert job.ids_seen_at_poll == ["job-1", "job-1"]
    assert (result.response, _only_row(ledger).status) == (
        "clip.mp4",
        ProviderCallStatus.SUCCEEDED,
    )


async def test_pipeline_job_past_its_deadline_stays_submitted(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, *_job_answers(*["running"] * 5))

    with pytest.raises(ProviderPollTimeoutError):
        await pipeline.run_job(_spec("0.50"), Job(adapter, ledger))

    row = _only_row(ledger)
    assert (row.status, row.job_id, row.cost_usd) == (
        ProviderCallStatus.SUBMITTED,
        "job-1",
        Decimal("0.50"),
    )


async def test_pipeline_resume_polls_the_open_job_instead_of_resubmitting(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, _ = _setup(
        tmp_path, httpx.Response(200, json={"state": "done", "answer": "clip.mp4"})
    )
    call_id = await ledger.reserve(_spec(), _hash(_spec()))
    await ledger.attach_job(call_id, "job-9")
    job = Job(adapter, ledger)

    result = await pipeline.run_job(_spec(), job)

    assert (job.submitted, [r.url.path for r in vendor.requests]) == (
        0,
        ["/v1/generate/job-9"],
    )
    assert (result.receipt.call_id, _only_row(ledger).status) == (
        call_id,
        ProviderCallStatus.SUCCEEDED,
    )


async def test_pipeline_resume_does_not_check_the_budget_again(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(
        tmp_path, httpx.Response(200, json={"state": "done", "answer": "clip.mp4"}), budget="0.55"
    )
    call_id = await ledger.reserve(_spec("0.50"), _hash(_spec("0.50")))
    await ledger.attach_job(call_id, "job-9")

    result = await pipeline.run_job(_spec("0.50"), Job(adapter, ledger))

    assert result.response == "clip.mp4"


async def test_pipeline_failed_job_is_recorded_as_failed(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, *_job_answers("failed"))

    with pytest.raises(ProviderJobFailedError):
        await pipeline.run_job(_spec("0.50"), Job(adapter, ledger))

    row = _only_row(ledger)
    assert (row.status, row.cost_usd) == (ProviderCallStatus.FAILED, Decimal("0.50"))


async def test_pipeline_rejected_submit_is_failed_at_no_cost(tmp_path: Path) -> None:
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, httpx.Response(422))

    with pytest.raises(ProviderRequestError):
        await pipeline.run_job(_spec(), Job(adapter, ledger))

    row = _only_row(ledger)
    assert (row.status, row.cost_usd, row.job_id) == (ProviderCallStatus.FAILED, Decimal(0), None)


async def test_pipeline_job_cache_hit_makes_no_http_call(tmp_path: Path) -> None:
    pipeline, vendor, adapter, ledger, cache = _setup(tmp_path)
    cache.put_json(_hash(_spec()), "cached.mp4")

    result = await pipeline.run_job(_spec(), Job(adapter, ledger))

    assert (result.response, vendor.requests, ledger.rows) == ("cached.mp4", [], {})


@pytest.mark.parametrize(
    ("poll_failure", "expected"),
    [
        pytest.param(
            [httpx.Response(503)] * 3, ProviderServerError, id="5xx-until-retries-run-out"
        ),
        pytest.param([httpx.Response(404)], ProviderRequestError, id="status-endpoint-404"),
        pytest.param([httpx.ReadTimeout("slow")] * 3, ProviderTimeoutError, id="no-answer"),
        pytest.param([httpx.Response(200, json={})], KeyError, id="unreadable-status"),
    ],
)
async def test_pipeline_poll_error_leaves_an_accepted_job_open_for_resume(
    tmp_path: Path,
    poll_failure: list[httpx.Response | Exception],
    expected: type[Exception],
) -> None:
    done = httpx.Response(200, json={"state": "done", "answer": "clip.mp4"})
    first_answers = [httpx.Response(200, json={"id": "job-1"}), *poll_failure, done]
    pipeline, _, adapter, ledger, _ = _setup(tmp_path, *first_answers)
    job = Job(adapter, ledger)
    with pytest.raises(expected):
        await pipeline.run_job(_spec("0.50"), job)
    row = _only_row(ledger)
    assert (row.status, row.cost_usd, row.job_id) == (
        ProviderCallStatus.SUBMITTED,
        Decimal("0.50"),
        "job-1",
    )

    result = await pipeline.run_job(_spec("0.50"), job)

    assert (job.submitted, result.response, row.status) == (
        1,
        "clip.mp4",
        ProviderCallStatus.SUCCEEDED,
    )
