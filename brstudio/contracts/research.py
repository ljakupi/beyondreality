"""Dossier: the research stage's cited sources and the factual claims they support."""

from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AwareDatetime,
    Field,
    HttpUrl,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)

from brstudio.contracts.base import Artifact, ContractModel, ItemId, NonBlank, duplicates

# A lowercase host name with at least one dot, such as `nasa.gov`.
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
Domain = Annotated[str, StringConstraints(pattern=rf"^(?:{_LABEL}\.)+{_LABEL}$")]
# Pydantic exports HttpUrl as `format: uri`, which also admits ftp: or mailto: and which not every
# structured-output API supports. The pattern keeps the schema as strict as the model.
WebUrl = Annotated[
    HttpUrl,
    WithJsonSchema({"type": "string", "pattern": r"^https?://[^\s/?#]+\S*$", "maxLength": 2083}),
]


class SourceTier(StrEnum):
    """How trustworthy a source's domain is.

    primary: peer-reviewed journals, science and space agencies, official records.
    secondary: established newspapers, broadcasters and reference works.
    tertiary: everything else, such as blogs and forums.
    """

    PRIMARY = "primary"
    SECONDARY = "secondary"
    TERTIARY = "tertiary"


class Source(ContractModel):
    """One web page the research cites, with the passage that supports its claims."""

    id: ItemId = Field(description="A short id that claims cite, such as s1.")
    url: WebUrl = Field(description="The page's full http or https URL.")
    domain: Domain = Field(
        description=(
            "The page's registrable domain in lowercase, such as nasa.gov for "
            "https://science.nasa.gov/…. Two sources count as independent only on "
            "different domains."
        )
    )
    tier: SourceTier = Field(description="How trustworthy the domain is.")
    title: NonBlank = Field(description="The page's title, used when the video cites it.")
    retrieved_at: AwareDatetime = Field(
        description="When the page was read, as an ISO 8601 timestamp with a timezone."
    )
    excerpt: NonBlank = Field(
        description=(
            "The passage from the page, quoted word for word, that supports the claims citing "
            "it. The fact-check reads only this, so it must contain the evidence."
        )
    )

    @model_validator(mode="after")
    def _url_on_domain(self) -> Self:
        host = self.url.host or ""
        if host != self.domain and not host.endswith(f".{self.domain}"):
            raise ValueError(f"source {self.id!r}: {host!r} is not on the domain {self.domain!r}")
        return self


class Claim(ContractModel):
    """One factual statement the narration may make, and the sources that support it."""

    id: ItemId = Field(description="A short id that script lines cite, such as c1.")
    text: NonBlank = Field(description="The claim as one plain, checkable sentence.")
    source_ids: tuple[ItemId, ...] = Field(
        min_length=1, description="Ids of the sources that support the claim."
    )
    key: bool = Field(
        description=(
            "True when the story depends on the claim. Key claims need two or more "
            "independent sources."
        )
    )


class Dossier(Artifact):
    """The research behind a production: sources, and the claims each one supports."""

    kind: ClassVar[str] = "dossier"

    schema_version: Literal["1.0"] = Field(description='Version of this contract. Always "1.0".')
    topic: NonBlank = Field(description="The production's topic, as given.")
    sources: tuple[Source, ...] = Field(min_length=1, description="Every page the claims cite.")
    claims: tuple[Claim, ...] = Field(
        min_length=1, description="The factual claims the script may use."
    )

    @model_validator(mode="after")
    def _ids_and_urls_are_unique(self) -> Self:
        for label, ids in (
            ("source", (s.id for s in self.sources)),
            ("claim", (c.id for c in self.claims)),
        ):
            if repeated := duplicates(ids):
                raise ValueError(f"duplicate {label} id {repeated[0]!r}")
        seen: dict[str, str] = {}
        for source in self.sources:
            if (first := seen.setdefault(str(source.url), source.id)) != source.id:
                raise ValueError(f"the same URL appears in sources {first!r} and {source.id!r}")
        return self

    @model_validator(mode="after")
    def _claims_cite_known_sources(self) -> Self:
        known = {s.id for s in self.sources}
        for claim in self.claims:
            if repeated := duplicates(claim.source_ids):
                raise ValueError(f"claim {claim.id!r} cites source {repeated[0]!r} more than once")
            for source_id in claim.source_ids:
                if source_id not in known:
                    raise ValueError(f"claim {claim.id!r} cites unknown source {source_id!r}")
        return self
