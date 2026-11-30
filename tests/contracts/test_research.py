import copy
import json
from typing import Any

import pytest
from pydantic import ValidationError

from brstudio.contracts.base import schema_version_of
from brstudio.contracts.research import Claim, Dossier, Source, SourceTier

VALID: dict[str, Any] = {
    "schema_version": "1.0",
    "topic": "What if Earth had rings",
    "sources": [
        {
            "id": "s1",
            "url": "https://science.nasa.gov/saturn/rings/",
            "domain": "nasa.gov",
            "tier": "primary",
            "title": "Saturn's Rings",
            "retrieved_at": "2026-11-30T09:00:00Z",
            "excerpt": "Saturn's rings are made of billions of pieces of ice and rock.",
        },
        {
            "id": "s2",
            "url": "https://www.britannica.com/place/Saturn-planet/The-ring-system",
            "domain": "britannica.com",
            "tier": "secondary",
            "title": "Saturn: The ring system",
            "retrieved_at": "2026-11-30T09:01:00+00:00",
            "excerpt": "The rings consist mostly of water ice.",
        },
    ],
    "claims": [
        {
            "id": "c1",
            "text": "Saturn's rings are made mostly of water ice.",
            "source_ids": ["s1", "s2"],
            "key": True,
        },
        {"id": "c2", "text": "Saturn's rings contain rock.", "source_ids": ["s1"], "key": False},
    ],
}


def _validate(data: dict[str, Any]) -> Dossier:
    return Dossier.model_validate_json(json.dumps(data))


def _with(path: str, value: Any) -> dict[str, Any]:
    """A deep copy of VALID with the dotted `path` (list indexes allowed) set to `value`."""
    data = copy.deepcopy(VALID)
    *parents, last = path.split(".")
    target: Any = data
    for part in parents:
        target = target[int(part)] if part.isdigit() else target[part]
    target[int(last) if last.isdigit() else last] = value
    return data


def test_dossier_accepts_sources_and_claims() -> None:
    dossier = _validate(VALID)

    assert [s.tier for s in dossier.sources] == [SourceTier.PRIMARY, SourceTier.SECONDARY]
    assert dossier.claims[0].source_ids == ("s1", "s2")


def test_dossier_reads_timestamps_as_timezone_aware() -> None:
    assert _validate(VALID).sources[0].retrieved_at.utcoffset() is not None


def test_dossier_rejects_a_timestamp_without_a_timezone() -> None:
    with pytest.raises(ValidationError, match="retrieved_at"):
        _validate(_with("sources.0.retrieved_at", "2026-11-30T09:00:00"))


@pytest.mark.parametrize("field", ["sources", "claims"])
def test_dossier_needs_at_least_one(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        _validate(_with(field, []))


def test_dossier_rejects_a_claim_without_sources() -> None:
    with pytest.raises(ValidationError, match="source_ids"):
        _validate(_with("claims.0.source_ids", []))


def test_dossier_rejects_a_claim_citing_an_unknown_source() -> None:
    with pytest.raises(ValidationError, match="claim 'c2' cites unknown source 's9'"):
        _validate(_with("claims.1.source_ids", ["s9"]))


def test_dossier_rejects_a_claim_citing_a_source_twice() -> None:
    with pytest.raises(ValidationError, match="claim 'c1' cites source 's1' more than once"):
        _validate(_with("claims.0.source_ids", ["s1", "s1"]))


def test_dossier_rejects_duplicate_source_ids() -> None:
    with pytest.raises(ValidationError, match="duplicate source id 's1'"):
        _validate(_with("sources.1.id", "s1"))


def test_dossier_rejects_duplicate_claim_ids() -> None:
    with pytest.raises(ValidationError, match="duplicate claim id 'c1'"):
        _validate(_with("claims.1.id", "c1"))


def test_dossier_rejects_the_same_url_twice() -> None:
    data = _with("sources.1.url", VALID["sources"][0]["url"])
    data["sources"][1]["domain"] = "nasa.gov"

    with pytest.raises(ValidationError, match="the same URL appears in sources 's1' and 's2'"):
        _validate(data)


@pytest.mark.parametrize("url", ["https://nasa.gov/x", "https://www.nasa.gov/x"])
def test_source_accepts_a_url_on_its_domain_or_a_subdomain(url: str) -> None:
    assert _validate(_with("sources.0.url", url)).sources[0].domain == "nasa.gov"


@pytest.mark.parametrize("url", ["https://notnasa.gov/x", "https://nasa.gov.evil.com/x"])
def test_source_rejects_a_url_off_its_domain(url: str) -> None:
    with pytest.raises(ValidationError, match=r"is not on the domain 'nasa\.gov'"):
        _validate(_with("sources.0.url", url))


@pytest.mark.parametrize("url", ["ftp://nasa.gov/x", "nasa.gov/x", "https://"])
def test_source_rejects_a_url_that_is_not_http(url: str) -> None:
    with pytest.raises(ValidationError, match="url"):
        _validate(_with("sources.0.url", url))


@pytest.mark.parametrize("domain", ["NASA.gov", "nasa", "https://nasa.gov", ".nasa.gov"])
def test_source_rejects_a_domain_that_is_not_a_lowercase_host_name(domain: str) -> None:
    with pytest.raises(ValidationError, match="domain"):
        _validate(_with("sources.0.domain", domain))


def test_source_rejects_an_unknown_tier() -> None:
    with pytest.raises(ValidationError, match="tier"):
        _validate(_with("sources.0.tier", "blog"))


@pytest.mark.parametrize(("path", "value"), [("claims.0.key", "true"), ("sources.0.id", 1)])
def test_dossier_json_does_not_coerce_types(path: str, value: Any) -> None:
    with pytest.raises(ValidationError):
        _validate(_with(path, value))


def test_dossier_round_trips_through_json() -> None:
    dossier = _validate(VALID)

    assert Dossier.model_validate_json(dossier.model_dump_json()) == dossier


def test_dossier_reports_its_kind_and_version() -> None:
    assert (Dossier.kind, schema_version_of(Dossier)) == ("dossier", "1.0")


@pytest.mark.parametrize("model", [Dossier, Source, Claim])
def test_dossier_documents_every_field(model: type[Dossier | Source | Claim]) -> None:
    assert [name for name, f in model.model_fields.items() if not f.description] == []
