"""Stage 3, script v0: the text model writes the narration as a `Script`, gated on its schema.

The critic rubric and the length check (gate 3) arrive in M6 (#41), and grounding in the
research dossier in #40. Until then lines cite no claims.
"""

from dataclasses import dataclass

from brstudio.contracts.gate import GateResult
from brstudio.contracts.script import Script
from brstudio.providers.base import Message, TextRequest
from brstudio.stages.base import StageContext, StageSpec, Upstream, schema_gate
from brstudio.stages.prompts import load_prompt

NAME = "script"
PROMPT = "script/script.v1"
# A registry key from models.yaml, never a vendor id (red line 8).
MODEL_KEY = "openai_text"
# Room for a 15-minute script (about 2,250 words as JSON) plus the model's reasoning. The
# reservation counts the whole cap, so it stays well under the per-video budget.
MAX_OUTPUT_TOKENS = 16_000


@dataclass(frozen=True, slots=True)
class ScriptInputs:
    """What the script is written from: the topic, its target length and the banned claims."""

    topic: str
    target_minutes: float
    words_per_minute: int
    hook_window_s: float
    banned_claims: tuple[str, ...]

    @property
    def target_words(self) -> int:
        """Words to write so the narration runs the target length."""
        return round(self.target_minutes * self.words_per_minute)

    @property
    def target_seconds(self) -> int:
        """The target length in whole seconds."""
        return round(self.target_minutes * 60)


def inputs(ctx: StageContext, upstream: Upstream) -> ScriptInputs:
    """The production's topic and length, with the brand bible's pacing and banned claims."""
    return ScriptInputs(
        topic=ctx.production.title,
        target_minutes=ctx.production.target_minutes,
        words_per_minute=ctx.brand.pacing.words_per_minute,
        hook_window_s=ctx.brand.pacing.hook_window_s,
        banned_claims=ctx.brand.banned.claims,
    )


def render_prompt(ctx: StageContext, inputs: ScriptInputs) -> str:
    """The generator prompt, with the last gate's feedback on a retry."""
    return load_prompt(PROMPT).render(
        topic=inputs.topic,
        target_minutes=f"{inputs.target_minutes:g}",
        target_seconds=inputs.target_seconds,
        target_words=inputs.target_words,
        words_per_minute=inputs.words_per_minute,
        hook_window_s=f"{inputs.hook_window_s:g}",
        banned_claims=inputs.banned_claims,
        feedback=ctx.feedback if ctx.attempt > 1 else (),
    )


async def run(ctx: StageContext, inputs: ScriptInputs) -> Script:
    """Ask the text model for the script, as structured output validated against `Script`."""
    request = TextRequest(
        model_key=MODEL_KEY,
        messages=(Message("user", render_prompt(ctx, inputs)),),
        production_id=ctx.production.id,
        max_output_tokens=MAX_OUTPUT_TOKENS,
    )
    result = await ctx.providers.text.generate_structured(request, Script)
    ctx.log.info(
        "script.written",
        lines=len(result.value.lines),
        estimated_s=round(result.value.estimated_s, 1),
        cached=result.receipt.cached,
        cost_usd=str(result.receipt.cost_usd),
    )
    return result.value


async def gate(ctx: StageContext, artifact: Script) -> GateResult:
    """Gate v0: the schema only. The critic rubric and length check arrive with gate 3 (#41)."""
    return schema_gate(artifact)


STAGE = StageSpec(name=NAME, output=Script, inputs=inputs, run=run, gate=gate)
