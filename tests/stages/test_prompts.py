"""Prompt templates: front matter, strict inputs, and Jinja2 rendering."""

from pathlib import Path

import pytest

from brstudio.errors import PromptError
from brstudio.stages.prompts import PROMPTS_ROOT, ModelRole, load_prompt

GREETING = """\
---
inputs: [name, items]
output_schema: script
model_role: generator
---
Hello {{ name }}.
{% for item in items %}
- {{ item }}
{% endfor %}
"""


def _write(root: Path, name: str, text: str) -> None:
    path = root / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_load_prompt_reads_the_front_matter(tmp_path: Path) -> None:
    _write(tmp_path, "demo/greeting.v1", GREETING)

    prompt = load_prompt("demo/greeting.v1", root=tmp_path)

    assert (prompt.inputs, prompt.output_schema, prompt.model_role) == (
        ("name", "items"),
        "script",
        ModelRole.GENERATOR,
    )


def test_prompt_render_fills_every_input(tmp_path: Path) -> None:
    _write(tmp_path, "demo/greeting.v1", GREETING)
    prompt = load_prompt("demo/greeting.v1", root=tmp_path)

    text = prompt.render(name="Ada", items=("one", "two"))

    assert text == "Hello Ada.\n- one\n- two\n"


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        pytest.param({"name": "Ada"}, "missing: items", id="missing"),
        pytest.param({"name": "Ada", "items": (), "extra": 1}, "not declared: extra", id="extra"),
    ],
)
def test_prompt_render_refuses_inputs_that_differ_from_the_declared_ones(
    tmp_path: Path, values: dict[str, object], problem: str
) -> None:
    _write(tmp_path, "demo/greeting.v1", GREETING)
    prompt = load_prompt("demo/greeting.v1", root=tmp_path)

    with pytest.raises(PromptError, match=problem):
        prompt.render(**values)


def test_prompt_render_refuses_a_variable_the_front_matter_doesnt_declare(
    tmp_path: Path,
) -> None:
    _write(tmp_path, "demo/greeting.v1", GREETING.replace("{{ name }}", "{{ nickname }}"))
    prompt = load_prompt("demo/greeting.v1", root=tmp_path)

    with pytest.raises(PromptError, match="nickname"):
        prompt.render(name="Ada", items=())


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        pytest.param("Hello.\n", "front matter", id="no-front-matter"),
        pytest.param(GREETING.replace("model_role: generator", "model_role: poet"), "model_role"),
        pytest.param(GREETING.replace("script", "screenplay"), "output_schema"),
        pytest.param(GREETING.replace("[name, items]", "[name, name]"), "more than once"),
        pytest.param(GREETING + "{% if %}\n", "template", id="bad-jinja"),
        pytest.param(GREETING.replace("inputs: [name, items]\n", ""), "inputs", id="no-inputs"),
    ],
)
def test_load_prompt_refuses_a_bad_file(tmp_path: Path, text: str, problem: str) -> None:
    _write(tmp_path, "demo/greeting.v1", text)

    with pytest.raises(PromptError, match=problem):
        load_prompt("demo/greeting.v1", root=tmp_path)


@pytest.mark.parametrize("name", ["../secrets.v1", "demo/greeting", "/etc/passwd.v1", "Demo/x.v1"])
def test_load_prompt_refuses_a_name_that_isnt_stage_slash_name_version(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(PromptError, match="prompt name"):
        load_prompt(name, root=tmp_path)


def test_load_prompt_says_which_file_is_missing(tmp_path: Path) -> None:
    with pytest.raises(PromptError, match=r"demo/absent\.v1\.md"):
        load_prompt("demo/absent.v1", root=tmp_path)


def test_prompts_root_is_the_repository_prompts_folder() -> None:
    assert (PROMPTS_ROOT / "script" / "script.v1.md").is_file()
