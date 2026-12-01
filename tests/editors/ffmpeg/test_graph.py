import pytest

from brstudio.editors.ffmpeg.graph import FilterGraph, filter_, render_value, seconds


@pytest.mark.parametrize(
    ("value", "text"),
    [(4.2, "4.2"), (1 / 30, "0.033333"), (2.0, "2"), (-0.0000001, "0"), (0.1 + 0.2, "0.3")],
)
def test_seconds_renders_at_most_six_decimals(value: float, text: str) -> None:
    assert seconds(value) == text


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("PTS-STARTPTS", "PTS-STARTPTS"),
        ("a:b", "'a:b'"),
        ("it's", "'it'\\''s'"),
        ("x,y", "'x,y'"),
        (True, "1"),
        (12, "12"),
    ],
)
def test_render_value_quotes_text_the_graph_syntax_would_split(value: str | int, text: str) -> None:
    assert render_value(value) == text


def test_filter_renders_positional_then_named_options() -> None:
    rendered = filter_("scale", 1920, 1080, force_original_aspect_ratio="decrease").render()

    assert rendered == "scale=1920:1080:force_original_aspect_ratio=decrease"


def test_filter_graph_renders_one_chain_per_line() -> None:
    graph = FilterGraph()
    graph.add(["0:v"], [filter_("fps", 30.0), filter_("setsar", 1)], "v0")
    graph.add(["v0", "v0b"], [filter_("concat", n=2)], "out")

    assert graph.render() == "[0:v]fps=30,setsar=1[v0];\n[v0][v0b]concat=n=2[out]"


def test_filter_graph_refuses_a_repeated_output_pad() -> None:
    graph = FilterGraph()
    graph.add(["0:v"], [filter_("null")], "v0")

    with pytest.raises(ValueError, match=r"\[v0\] is already an output"):
        graph.add(["1:v"], [filter_("null")], "v0")


def test_filter_graph_refuses_a_chain_without_filters() -> None:
    with pytest.raises(ValueError, match="no filters"):
        FilterGraph().add(["0:v"], [], "v0")
