"""Versioned prompt templates in `prompts/<stage>/<name>.v<N>.md`: YAML front matter + Jinja2.

The front matter declares the template's `inputs`, the contract it must produce
(`output_schema`) and whether a generator or a critic reads it (`model_role`). Rendering takes
exactly the declared inputs and fails on any undefined variable, so a template and its caller
can't drift apart silently. A released version is never edited: a change is a new `v<N+1>`
file, which also changes the request hash, so cached answers aren't reused for a new prompt.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import jinja2
import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from brstudio.contracts.base import validation_problems
from brstudio.contracts.registry import ARTIFACTS
from brstudio.errors import PromptError

# The repository's `prompts/` folder. brstudio runs from a checkout (`uv run`), like the brand
# bible; resolving from this file rather than the working directory lets `br` run from anywhere.
PROMPTS_ROOT = Path(__file__).resolve().parents[2] / "prompts"

_NAME = re.compile(r"^[a-z][a-z0-9_]*/[a-z][a-z0-9_]*\.v[1-9][0-9]*$")
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)

InputName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]


class ModelRole(StrEnum):
    """Who reads a prompt: the model making the output, or the critic grading it (red line 6)."""

    GENERATOR = "generator"
    CRITIC = "critic"


class _FrontMatter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inputs: tuple[InputName, ...] = Field(description="The variables the template uses.")
    output_schema: str = Field(description="The artifact kind the answer must be.")
    model_role: ModelRole


@dataclass(frozen=True, slots=True)
class Prompt:
    """One loaded prompt template, ready to render with exactly its declared inputs."""

    name: str
    inputs: tuple[str, ...]
    output_schema: str
    model_role: ModelRole
    template: jinja2.Template

    def render(self, **values: object) -> str:
        """The prompt text for these inputs. Missing, extra or undefined variables raise."""
        missing = [name for name in self.inputs if name not in values]
        extra = sorted(set(values) - set(self.inputs))
        if missing or extra:
            problems = []
            if missing:
                problems.append(f"missing: {', '.join(missing)}")
            if extra:
                problems.append(f"not declared: {', '.join(extra)}")
            raise PromptError(f"prompt {self.name} inputs are wrong ({'; '.join(problems)})")
        try:
            return self.template.render(values)
        except jinja2.UndefinedError as error:
            raise PromptError(f"prompt {self.name} uses an undeclared variable: {error}") from error


def load_prompt(name: str, *, root: Path = PROMPTS_ROOT) -> Prompt:
    """Load `<root>/<name>.md`; `name` is `<stage>/<name>.v<N>`, such as `script/script.v1`."""
    if not _NAME.fullmatch(name):
        raise PromptError(
            f"bad prompt name {name!r}: use <stage>/<name>.v<N>, e.g. script/script.v1"
        )
    path = root / f"{name}.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise PromptError(f"can't read prompt {name} at {path}: {error.strerror}") from error
    match = _FRONT_MATTER.match(text)
    if match is None:
        raise PromptError(f"prompt {name} must start with front matter between --- lines")
    meta = _front_matter(name, match.group(1))
    return Prompt(
        name=name,
        inputs=meta.inputs,
        output_schema=meta.output_schema,
        model_role=meta.model_role,
        template=_compile(name, match.group(2)),
    )


def _front_matter(name: str, text: str) -> _FrontMatter:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise PromptError(f"prompt {name} front matter isn't valid YAML: {error}") from error
    if not isinstance(data, Mapping):
        raise PromptError(f"prompt {name} front matter must be a mapping")
    try:
        meta = _FrontMatter.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(validation_problems(error))
        raise PromptError(f"prompt {name} front matter: {problems}") from error
    if len(set(meta.inputs)) != len(meta.inputs):
        raise PromptError(f"prompt {name} front matter names an input more than once")
    if meta.output_schema not in ARTIFACTS:
        known = ", ".join(sorted(ARTIFACTS))
        raise PromptError(
            f"prompt {name} output_schema {meta.output_schema!r} is not one of {known}"
        )
    return meta


def _compile(name: str, body: str) -> jinja2.Template:
    # Prompts are plain text for a model, not HTML, so nothing is escaped.
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    try:
        return environment.from_string(body)
    except jinja2.TemplateSyntaxError as error:
        raise PromptError(f"prompt {name} template line {error.lineno}: {error.message}") from error
