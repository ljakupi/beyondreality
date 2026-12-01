"""An FFmpeg filtergraph as data: chains of filters between labelled pads, rendered to a string.

Building the graph as values (rather than formatting strings as we go) keeps the plan-to-graph
code readable and lets tests compare the rendered graph with a snapshot without running FFmpeg
(.claude/rules/media.md). Values are rendered deterministically: numbers to at most six
decimals, and any text with a character the graph syntax gives meaning to is quoted.
"""

from collections.abc import Sequence
from dataclasses import dataclass

type Value = str | int | float

# Characters that end or split an option value in a filtergraph, so a value holding one is quoted.
_SPECIAL = frozenset("\\':,;[]= \t\n")


@dataclass(frozen=True, slots=True)
class Filter:
    """One filter and its options, in order. A `None` key is a positional option."""

    name: str
    options: tuple[tuple[str | None, Value], ...] = ()

    def render(self) -> str:
        """The filter as FFmpeg reads it, such as `trim=start_frame=0:end_frame=90`."""
        if not self.options:
            return self.name
        parts = [
            render_value(value) if key is None else f"{key}={render_value(value)}"
            for key, value in self.options
        ]
        return f"{self.name}={':'.join(parts)}"


def filter_(name: str, *positional: Value, **options: Value) -> Filter:
    """A Filter from positional options, then keyword options in the order given."""
    pairs: list[tuple[str | None, Value]] = [(None, value) for value in positional]
    pairs.extend(options.items())
    return Filter(name, tuple(pairs))


@dataclass(frozen=True, slots=True)
class Chain:
    """Filters applied in order, from input pads to output pads, such as `[0:v]fps=30[v0]`."""

    inputs: tuple[str, ...]
    filters: tuple[Filter, ...]
    outputs: tuple[str, ...]

    def render(self) -> str:
        """The chain as one statement of a filtergraph."""
        pads_in = "".join(f"[{label}]" for label in self.inputs)
        pads_out = "".join(f"[{label}]" for label in self.outputs)
        return f"{pads_in}{','.join(f.render() for f in self.filters)}{pads_out}"


class FilterGraph:
    """A filtergraph built chain by chain. Labels must be unique outputs, used once as inputs."""

    def __init__(self) -> None:
        self._chains: list[Chain] = []
        self._outputs: set[str] = set()

    @property
    def chains(self) -> tuple[Chain, ...]:
        """The chains added so far, in order."""
        return tuple(self._chains)

    def add(self, inputs: Sequence[str], filters: Sequence[Filter], output: str) -> str:
        """Add a chain from `inputs` through `filters` to the pad `output`, and return `output`."""
        if not filters:
            raise ValueError(f"the chain to [{output}] has no filters")
        if output in self._outputs:
            raise ValueError(f"the pad [{output}] is already an output")
        self._outputs.add(output)
        self._chains.append(Chain(tuple(inputs), tuple(filters), (output,)))
        return output

    def render(self) -> str:
        """The whole graph, one chain per line, as `-filter_complex` reads it."""
        return ";\n".join(chain.render() for chain in self._chains)


def render_value(value: Value) -> str:
    """An option value as text: numbers without float noise, text quoted when it must be."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return seconds(value)
    if any(char in _SPECIAL for char in value):
        return "'" + value.replace("\\", "\\\\").replace("'", "'\\''") + "'"
    return value


def seconds(value: float) -> str:
    """A number with at most six decimals and no trailing zeros, such as 4.2 or 0.033333."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text
