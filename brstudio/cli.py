"""The `br` command line: the only layer that talks to the terminal."""

import asyncio
import json
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

import httpx
import psycopg
import typer
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brstudio import __version__
from brstudio.brand.bible import DEFAULT_PATH as DEFAULT_BRAND_BIBLE
from brstudio.brand.bible import (
    load_brand_bible,
    look_model_problems,
    missing_files,
    placeholder_warnings,
    reference_warnings,
)
from brstudio.config.gates import load_gates
from brstudio.config.models import ModelRegistry, load_models
from brstudio.config.secrets import Secret, SecretName, SecretStore
from brstudio.config.settings import Settings, describe, load_settings, mask_url_password
from brstudio.contracts.base import schema_version_of, validation_problems
from brstudio.contracts.brand import BrandBible
from brstudio.contracts.registry import ARTIFACTS, artifact_model
from brstudio.contracts.render import Render
from brstudio.contracts.schemas import render_schemas, write_schemas
from brstudio.db.engine import create_db_engine, session_factory
from brstudio.db.models import ArtifactRecord, Pillar, Production
from brstudio.db.productions import find_production
from brstudio.demo import run_offline_demo
from brstudio.doctor.base import CheckResult, Status, any_failed, run_checks
from brstudio.doctor.builtin import builtin_checks
from brstudio.errors import (
    BrandBibleError,
    BrStudioError,
    LibraryError,
    ModelRegistryError,
    SecretStoreError,
    SettingsError,
)
from brstudio.logging import (
    LogFormat,
    LogLevel,
    configure_logging,
    get_logger,
    resolve_log_options,
)
from brstudio.orchestrator.dry_run import RunEstimate, estimate_run
from brstudio.orchestrator.retake import (
    RetakePlan,
    RetakeResult,
    estimate_retake,
    plan_retake,
    run_retake,
    unnamed_references,
)
from brstudio.orchestrator.retake_subject import (
    SubjectRetakePlan,
    SubjectRetakeResult,
    estimate_subject_retake,
    plan_subject_retake,
    run_subject_retake,
)
from brstudio.orchestrator.run import PipelineConfig, RunReport, run_production, stages_through
from brstudio.orchestrator.runner import RunSetup
from brstudio.orchestrator.tryout import (
    DEFAULT_SLUG,
    TryRequest,
    TryResult,
    TrySetup,
    estimate_try,
    run_try,
)
from brstudio.providers.base import ImageRequest, VideoRequest
from brstudio.providers.cache import ResponseCache
from brstudio.providers.call_ledger import PostgresCallLedger
from brstudio.providers.estimates import PlannedCall
from brstudio.providers.factory import CACHE_DIR, Services, build_providers
from brstudio.providers.ledger import CostLedger, LedgerSummary
from brstudio.providers.priced import REFUSALS
from brstudio.store.artifacts import ArtifactStore
from brstudio.store.assets import AssetStore
from brstudio.store.productions import NewProduction, create_production, production_folder

# Crash output never shows local variables: a frame's locals can hold an API key.
app = typer.Typer(
    name="br", no_args_is_help=True, add_completion=False, pretty_exceptions_show_locals=False
)
config_app = typer.Typer(help="Inspect the configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")
secrets_app = typer.Typer(
    help="Store API keys in the macOS Keychain and check which are set.", no_args_is_help=True
)
app.add_typer(secrets_app, name="secrets")
try_app = typer.Typer(
    help="Make one paid still or clip through the providers, for style frames and model tests.",
    no_args_is_help=True,
)
app.add_typer(try_app, name="try")
brand_app = typer.Typer(
    help="Check the brand bible (brand/brand_bible.yaml).", no_args_is_help=True
)
app.add_typer(brand_app, name="brand")


@dataclass
class _Invocation:
    """The global options of one `br` run, and the settings once a command asks for them."""

    verbose: bool
    log_json: bool
    offline: bool = False
    settings: Settings | None = field(default=None)

    def force_offline(self) -> None:
        """Switch to fake providers, including settings already loaded: never silently online."""
        self.offline = True
        if self.settings is not None and not self.settings.offline:
            self.settings = self.settings.model_copy(update={"offline": True})

    def load(self) -> Settings:
        """Load settings and configure logging on first use. Bad settings exit 2 with a message."""
        if self.settings is None:
            try:
                self.settings = load_settings()
            except SettingsError as error:
                typer.echo(f"br: {error}", err=True)
                raise typer.Exit(code=2) from error
            if self.offline:
                self.settings = self.settings.model_copy(update={"offline": True})
            level, fmt = resolve_log_options(
                self.settings.log_level,
                self.settings.log_format,
                verbose=self.verbose,
                log_json=self.log_json,
            )
            configure_logging(level, fmt)
            get_logger().debug("settings.loaded", **describe(self.settings))
        return self.settings


def _print_version(value: bool) -> None:
    """Print the package version and exit, for the eager --version option."""
    if value:
        typer.echo(f"br {__version__}")
        raise typer.Exit


@app.callback()
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Log debug messages (overrides BR_LOG_LEVEL).")
    ] = False,
    log_json: Annotated[
        bool, typer.Option("--log-json", help="Write logs as JSON lines (overrides BR_LOG_FORMAT).")
    ] = False,
    offline: Annotated[
        bool,
        typer.Option(
            "--offline", help="Use fake providers; never call a paid API (overrides BR_OFFLINE)."
        ),
    ] = False,
) -> None:
    """Beyond Reality Studio: take a documentary from an idea to a published video."""
    # Settings load lazily (see _settings), so `--help` on any command works with a broken config.
    # Until then, log from the flags alone, so logs never land on stdout.
    configure_logging(
        *resolve_log_options(LogLevel.INFO, LogFormat.AUTO, verbose=verbose, log_json=log_json)
    )
    ctx.obj = _Invocation(verbose=verbose, log_json=log_json, offline=offline)


def _settings(ctx: typer.Context, *, offline: bool = False) -> Settings:
    """The settings for this run. Every command that needs config calls this first.

    `offline` is a command's own --offline flag, which adds to the global one.
    """
    invocation = ctx.find_root().obj
    if not isinstance(invocation, _Invocation):
        raise BrStudioError("commands must run under the br app")
    if offline:
        invocation.force_offline()
    return invocation.load()


@config_app.command("show")
def config_show(ctx: typer.Context) -> None:
    """Print the effective settings as BR_NAME=value lines. Secrets are never settings."""
    for name, value in describe(_settings(ctx)).items():
        typer.echo(f"{name}={value}")


def _keychain_failed(error: SecretStoreError) -> typer.Exit:
    """Report a Keychain failure on stderr; the caller raises the returned exit (code 1)."""
    typer.echo(f"br: {error}", err=True)
    return typer.Exit(code=1)


@secrets_app.command("status")
def secrets_status() -> None:
    """Print each API key as present or missing. Never prints a value."""
    try:
        status = SecretStore.from_keychain().status()
    except SecretStoreError as error:
        raise _keychain_failed(error) from error
    for name, present in status.items():
        typer.echo(f"{name}: {'present' if present else 'missing'}")


@secrets_app.command("set")
def secrets_set(
    name: Annotated[SecretName, typer.Argument(help="Which API key to store.")],
) -> None:
    """Store an API key in the Keychain. The prompt hides what you type or paste."""
    value: str = typer.prompt(f"{name} API key", hide_input=True).strip()
    if not value:
        typer.echo("br: the key is empty, so nothing was stored.", err=True)
        raise typer.Exit(code=1)
    try:
        replaced = SecretStore.from_keychain().store(name, Secret(value))
    except SecretStoreError as error:
        raise _keychain_failed(error) from error
    typer.echo(f"{'Replaced' if replaced else 'Stored'} the {name} key in the Keychain.")


# --- database commands: br cost, br new, br status ---------------------------------


def _database_failed(message: str) -> typer.Exit:
    """Report a database problem on stderr; the caller raises the returned exit (code 1)."""
    typer.echo(f"br: {message}", err=True)
    return typer.Exit(code=1)


def _with_database[T](url: str, work: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run `work` in one session on a fresh engine (see _with_sessions)."""

    async def one_session(sessions: async_sessionmaker[AsyncSession]) -> T:
        async with sessions() as session:
            return await work(session)

    return _with_sessions(url, one_session)


def _with_sessions[T](
    url: str, work: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]]
) -> T:
    """Run `work` with a session factory on a fresh engine (see _with_engine)."""
    return _with_engine(url, lambda engine: work(session_factory(engine)))


def _with_engine[T](url: str, work: Callable[[AsyncEngine], Awaitable[T]]) -> T:
    """Run `work` with a fresh engine, disposed afterwards. An unreachable or unmigrated
    database exits 1 with what to do, and never shows the URL's password."""

    async def run() -> T:
        engine = create_db_engine(url)
        try:
            return await work(engine)
        finally:
            await engine.dispose()

    try:
        return asyncio.run(run())
    except OperationalError as error:
        where = mask_url_password(url)
        message = f"can't reach Postgres at {where} ({error.orig}). See docs/setup.md."
        raise _database_failed(message) from error
    except ProgrammingError as error:
        if not isinstance(
            error.orig, psycopg.errors.UndefinedTable | psycopg.errors.UndefinedColumn
        ):
            raise
        message = "the database schema is out of date. Run: uv run alembic upgrade head"
        raise _database_failed(message) from error


async def _cost_summary(
    session: AsyncSession, slug: str
) -> tuple[Production, LedgerSummary] | None:
    """The production and its ledger summary, or None if no production has this slug."""
    production = await find_production(session, slug)
    if production is None:
        return None
    return production, await CostLedger(session).summary(production.id)


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _cost_lines(production: Production, summary: LedgerSummary) -> list[str]:
    """The `br cost` report: a total line, then one line per provider and model."""
    budget = production.budget_usd
    share = f"{summary.total_usd / budget:.1%}" if budget else "no budget"
    total = (
        f"{production.slug}: ${summary.total_usd:.4f} of ${budget:.4f} spent ({share}), "
        f"{_count(summary.calls, 'call')}"
    )
    lines = (
        f"  {line.provider} {line.model}: {_count(line.calls, 'call')}, ${line.cost_usd:.4f}"
        for line in summary.lines
    )
    return [total, *lines]


@app.command("cost")
def cost(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="The production's slug, e.g. earth-rings.")],
) -> None:
    """Print what a production has spent against its budget, per provider and model."""
    url = str(_settings(ctx).database_url)
    found = _with_database(url, lambda session: _cost_summary(session, slug))
    if found is None:
        raise _database_failed(f"No production with slug {slug!r}.")
    for line in _cost_lines(*found):
        typer.echo(line)


CENTI_CENT = Decimal("0.0001")  # productions.budget_usd is NUMERIC(12, 4)
MAX_BUDGET = Decimal(10) ** 8  # NUMERIC(12, 4) holds up to 99,999,999.9999
BUDGET_HELP = "The production's budget in US dollars (default $20); no call may pass it."


def _budget(value: str | None) -> str | None:
    """Typer callback: a budget is a finite amount in US dollars, 0 or more."""
    if value is None:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        amount = Decimal(-1)
    if not amount.is_finite() or not 0 <= amount < MAX_BUDGET:
        raise typer.BadParameter(
            f"must be an amount in US dollars, 0 or more and under {MAX_BUDGET:,}, got {value!r}"
        )
    return value


def _budget_usd(value: str | None) -> Decimal | None:
    """A `--budget` the callback checked, to the ledger's 4 decimal places (-0 as 0)."""
    return None if value is None else abs(Decimal(value)).quantize(CENTI_CENT)


def _positive_minutes(value: float) -> float:
    """Typer callback: a target length must be a finite number of minutes above 0."""
    if not math.isfinite(value) or value <= 0:
        raise typer.BadParameter(f"must be a number of minutes above 0, got {value}")
    return value


@app.command("new")
# Each parameter is a command-line option.
def new(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,
    topic: Annotated[
        str,
        typer.Argument(help='The topic, which is also the title, e.g. "What if Earth had rings".'),
    ],
    minutes: Annotated[
        float,
        typer.Option("--minutes", callback=_positive_minutes, help="Target length in minutes."),
    ],
    pillar: Annotated[Pillar, typer.Option(help="The content pillar.")] = Pillar.SCIENCE,
    slug: Annotated[
        str | None, typer.Option(help="The slug; made from the topic when left out.")
    ] = None,
    budget: Annotated[
        str | None, typer.Option("--budget", callback=_budget, help=BUDGET_HELP)
    ] = None,
) -> None:
    """Start a production: its idea and production rows, and library/NNNN-<slug>/."""
    settings = _settings(ctx)
    request = NewProduction(topic, minutes, pillar, slug, budget_usd=_budget_usd(budget))
    try:
        production = _with_database(
            str(settings.database_url),
            lambda session: create_production(session, settings.library_root, request),
        )
    except LibraryError as error:
        raise _database_failed(str(error)) from error
    folder = production_folder(settings.library_root, production)
    typer.echo(f"Created {production.slug} (#{production.folder_number:04d}) in {folder}")


@dataclass(frozen=True, slots=True)
class _StatusReport:
    production: Production
    artifacts: Sequence[ArtifactRecord]
    assets: int


async def _status_report(
    session: AsyncSession, library_root: Path, slug: str
) -> _StatusReport | None:
    production = await find_production(session, slug)
    if production is None:
        return None
    artifacts = await ArtifactStore(session, library_root).list(production)
    assets = await AssetStore(session, library_root).count(production)
    return _StatusReport(production, artifacts, assets)


def _status_lines(report: _StatusReport, library_root: Path) -> list[str]:
    """The `br status` report: the production, its folder, its artifacts and an asset count."""
    production = report.production
    number, folder = "", "none"
    if production.folder_number is not None:
        number = f" (#{production.folder_number:04d})"
        folder = str(production_folder(library_root, production))
    lines = [
        f"{production.slug}{number}: {production.title}",
        f"  state: {production.state}, {production.target_minutes:g} minutes, "
        f"budget ${production.budget_usd:.4f}",
        f"  folder: {folder}",
    ]
    if not report.artifacts:
        lines.append("  artifacts: none yet")
    else:
        lines.append("  artifacts:")
        lines += [
            f"    {a.kind} v{a.version} (schema {a.schema_version})  "
            f"{a.path}  sha256 {a.sha256[:12]}"
            for a in report.artifacts
        ]
    lines.append(f"  assets: {report.assets}")
    return lines


@app.command("status")
def status(
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="The production's slug, e.g. earth-rings.")],
) -> None:
    """Print a production's state, its library folder and the artifacts saved so far."""
    settings = _settings(ctx)
    report = _with_database(
        str(settings.database_url),
        lambda session: _status_report(session, settings.library_root, slug),
    )
    if report is None:
        raise _database_failed(f"No production with slug {slug!r}.")
    for line in _status_lines(report, settings.library_root):
        typer.echo(line)


# --- br run -------------------------------------------------------------------------


async def _run_pipeline(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    new: NewProduction,
    config: PipelineConfig,
) -> RunReport:
    """Build the run's providers (fakes offline; real adapters on a shared client) and run."""
    async with httpx.AsyncClient() as http:
        services = None
        if not settings.offline:
            ledger = PostgresCallLedger(sessions)
            services = Services(ledger=ledger, http=http, secrets=SecretStore.from_keychain())
        providers = build_providers(settings, services=services, registry=config.registry)
        setup = RunSetup(
            sessions,
            config.library_root,
            providers,
            config.brand,
            config.gates,
            config.registry,
            offline=settings.offline,
            brand_dir=config.brand_dir,
        )
        return await run_production(setup, new, config.stages)


def _estimate_lines(estimate: RunEstimate) -> list[str]:
    """What a dry run prints: the stages to run, each provider's planned calls, the total."""
    report, plan = estimate.report, estimate.plan
    production = report.production
    state = "new production" if report.created else "existing production"
    lines = [f"Estimate for {production.slug} ({state}; dry run on fakes, nothing kept):"]
    reused = [o.stage for o in report.outcomes if o.reused]
    lines.append(f"  runs: {', '.join(estimate.stages_to_run) or 'nothing'}")
    if reused:
        lines.append(f"  reuses: {', '.join(reused)}")
    for line in plan.lines():
        cached = f" ({line.cached} cached)" if line.cached else ""
        lines.append(
            f"  {line.provider} {line.model}: {_count(line.calls, 'call')}{cached}, "
            f"${line.cost_usd:.4f}"
        )
    budget, spent = production.budget_usd, report.before.total_usd
    lines.append(
        f"Estimated cost: ${plan.total_usd:.4f} for {_count(len(plan.calls), 'planned call')} "
        f"(budget ${budget:.4f}, ${spent:.4f} spent). It counts the retries the fakes "
        "needed; another retry after a failed gate costs more."
    )
    if spent + plan.total_usd > budget:
        lines.append(
            "Warning: that's over the budget left; the run will stop before the call that "
            "would pass it."
        )
    return lines


def _run_lines(
    report: RunReport, library_root: Path, estimate: RunEstimate | None = None
) -> list[str]:
    """What `br run` prints: the production, each stage's artifact, then the cost report
    (with what the dry run estimated, for a live run)."""
    production = report.production
    started = "started" if report.created else "picked up"
    folder = production_folder(library_root, production)
    lines = [f"{production.slug} (#{production.folder_number:04d}) {started} in {folder}"]
    lines += [
        f"  {o.stage}: {o.path} ({'reused' if o.reused else f'written, v{o.version}'})"
        for o in report.outcomes
    ]
    lines += [
        f"  {o.artifact.export} render: {folder / o.artifact.file.path}"
        for o in report.outcomes
        if isinstance(o.artifact, Render)
    ]
    this_run = f"This run: {_count(report.run_calls, 'call')}, ${report.run_cost_usd:.4f}"
    if estimate is not None:
        this_run += f" (estimated ${estimate.plan.total_usd:.4f})"
    lines.append(this_run)
    return [*lines, *_cost_lines(production, report.after)]


def _estimate(url: str, config: PipelineConfig, new: NewProduction) -> RunEstimate:
    """Run the dry run and print it. Problems a live run would hit exit 1 on stderr."""
    estimate = _with_engine(url, lambda engine: estimate_run(engine, config, new))
    for line in _estimate_lines(estimate):
        typer.echo(line)
    problems = estimate.plan.problems()
    if problems:
        raise _problems_found(
            "a live run would stop at these requests, so nothing was spent", problems
        )
    return estimate


CENT = Decimal("0.01")


def _confirm_spend(estimate: RunEstimate, *, yes: bool) -> None:
    """Ask before a live run spends; nothing to pay for, or --yes, goes ahead without asking.

    The question rounds the estimate up to the cent. No answer (stdin closed) spends nothing.
    """
    plan = estimate.plan
    if all(call.cost_usd == 0 for call in plan.calls):
        typer.echo("Nothing to pay for: every planned call is saved, cached or free.")
        return
    _ask_to_spend(plan.total_usd, estimate.report.production.slug, yes=yes)


def _ask_to_spend(total_usd: Decimal, slug: str, *, yes: bool) -> None:
    """Ask "Spend about $X on <slug>?", rounded up to the cent, unless --yes. "No", or no answer
    (stdin closed), exits 1 having spent nothing."""
    if yes:
        return
    total = total_usd.quantize(CENT, rounding=ROUND_UP)
    question = f"Spend about ${total:.2f} on {slug}?"
    try:
        confirmed = typer.confirm(question)
    except typer.Abort as error:  # no answer: stdin is closed or not a terminal
        typer.echo("", err=True)
        typer.echo("Nothing was spent: no answer. Pass --yes to spend without asking.", err=True)
        raise typer.Exit(code=1) from error
    if not confirmed:
        typer.echo("Nothing was spent.", err=True)
        raise typer.Exit(code=1)


def _known_stage(value: str | None) -> str | None:
    """Typer callback: --stop-after names one of the pipeline's stages."""
    if value is None:
        return None
    try:
        stages_through(value)
    except ValueError as error:
        raise typer.BadParameter(str(error)) from error
    return value


@app.command("run")
# Each parameter is a command-line option (those of `br new`, plus the run's own flags).
def run(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,
    topic: Annotated[
        str,
        typer.Argument(help='The topic, which is also the title, e.g. "What if Earth had rings".'),
    ],
    minutes: Annotated[
        float,
        typer.Option("--minutes", callback=_positive_minutes, help="Target length in minutes."),
    ],
    pillar: Annotated[Pillar, typer.Option(help="The content pillar.")] = Pillar.SCIENCE,
    slug: Annotated[
        str | None, typer.Option(help="The slug; made from the topic when left out.")
    ] = None,
    offline: Annotated[
        bool, typer.Option("--offline", help="Use fake providers; never call a paid API.")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Print the planned calls and their estimated cost, priced like the real "
            "providers, then stop. Spends nothing and keeps nothing.",
        ),
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Don't ask before spending the estimate.")
    ] = False,
    brand: Annotated[
        Path, typer.Option("--brand", dir_okay=False, help="The brand bible.")
    ] = DEFAULT_BRAND_BIBLE,
    look: Annotated[
        str | None,
        typer.Option(
            "--look",
            help="The brand-bible look to make the film in. A new production gets the default "
            "look without it; an existing one keeps its own.",
        ),
    ] = None,
    budget: Annotated[
        str | None,
        typer.Option(
            "--budget",
            callback=_budget,
            help=f"{BUDGET_HELP} Changes an existing production's, never below its spend.",
        ),
    ] = None,
    stop_after: Annotated[
        str | None,
        typer.Option(
            "--stop-after",
            callback=_known_stage,
            help="Stop once this stage is saved, e.g. keyframes to review the stills before any "
            "clip is paid for. A rerun without it carries on from there.",
        ),
    ] = None,
) -> None:
    """Run the pipeline for a topic and print what it cost. Rerunning reuses saved stages.

    A live run first prints the estimate (as --dry-run does) and asks before spending it.
    """
    settings = _settings(ctx, offline=offline)
    try:
        bible = load_brand_bible(brand)
    except BrandBibleError as error:
        raise _problems_found(str(error), error.problems) from error
    if look is not None and look not in bible.looks:
        known = ", ".join(sorted(bible.looks))
        raise _problems_found(f"{brand} has no look {look!r}", [f"known looks: {known}"])
    new = NewProduction(topic, minutes, pillar, slug, look, _budget_usd(budget))
    url = str(settings.database_url)
    try:
        config = PipelineConfig(
            settings.library_root,
            bible,
            load_gates(),
            load_models(),
            brand.parent,
            stages_through(stop_after),
        )
        estimate = None
        if dry_run or not settings.offline:
            estimate = _estimate(url, config, new)
            if dry_run:
                return
            _confirm_spend(estimate, yes=yes)
        report = _with_sessions(
            url, lambda sessions: _run_pipeline(sessions, settings, new, config)
        )
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    for line in _run_lines(report, settings.library_root, estimate):
        typer.echo(line)
    if stop_after is not None:
        typer.echo(f"Stopped after {stop_after}. Run it again without --stop-after to carry on.")


# --- br try still | clip (#144) ----------------------------------------------------------

SLUG_HELP = "The production the call is recorded under, made on first use."
YES_HELP = "Don't ask before spending the estimate."
OFFLINE_HELP = "Use fake providers; never call a paid API."


def _prompt_text(prompt: str | None, prompt_file: Path | None) -> str:
    """The prompt from --prompt or --prompt-file: exactly one of them, and not blank."""
    if prompt is not None and prompt_file is None:
        text = prompt
    elif prompt_file is not None and prompt is None:
        text = _read_prompt_file(prompt_file)
    else:
        raise typer.BadParameter("give exactly one of --prompt and --prompt-file")
    if not text.strip():
        raise typer.BadParameter("the prompt is empty")
    return text.strip()


def _read_prompt_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise typer.BadParameter(f"can't read {path}: {error.strerror}") from error


def _positive_seconds(value: float) -> float:
    """Typer callback: a clip's length is a finite number of seconds above 0."""
    if not math.isfinite(value) or value <= 0:
        raise typer.BadParameter(f"must be a number of seconds above 0, got {value}")
    return value


def _size(value: str) -> str:
    """Typer callback: a size is WIDTHxHEIGHT in pixels, both above 0."""
    width, _, height = value.lower().partition("x")
    if not (width.isdigit() and height.isdigit() and int(width) > 0 and int(height) > 0):
        raise typer.BadParameter(
            f"must be WIDTHxHEIGHT in pixels, such as 1920x1080, got {value!r}"
        )
    return value


async def _make_try(  # noqa: PLR0913  (the database, settings, registry, request, slug, budget)
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    registry: ModelRegistry,
    request: TryRequest,
    *,
    slug: str,
    budget: Decimal | None,
) -> TryResult:
    """Build the providers (fakes offline; real adapters on a shared client) and make it."""
    async with httpx.AsyncClient() as http:
        services = None
        if not settings.offline:
            ledger = PostgresCallLedger(sessions)
            services = Services(ledger=ledger, http=http, secrets=SecretStore.from_keychain())
        providers = build_providers(settings, services=services, registry=registry)
        setup = TrySetup(sessions, settings.library_root, providers, registry)
        return await run_try(setup, request, slug=slug, budget=budget)


def _try(  # noqa: PLR0913  (the context, the request and four command-line options)
    ctx: typer.Context,
    request: TryRequest,
    *,
    slug: str,
    budget: str | None,
    yes: bool,
    offline: bool,
) -> None:
    """Price `request`, ask before a paid call, make it, and print where the file went."""
    settings = _settings(ctx, offline=offline)
    registry = load_models()
    try:
        planned = estimate_try(registry, ResponseCache(settings.library_root / CACHE_DIR), request)
    except REFUSALS as error:
        raise _database_failed(f"nothing was sent: {error}") from error
    if settings.offline:
        typer.echo("Offline: fake providers, nothing to pay for.")
    else:
        cached = " (cached)" if planned.cached else ""
        typer.echo(f"Estimate: {planned.provider} {planned.model}: ${planned.cost_usd:.4f}{cached}")
        if planned.cost_usd > 0:
            _ask_to_spend(planned.cost_usd, slug, yes=yes)
    url = str(settings.database_url)
    try:
        result = _with_sessions(
            url,
            lambda sessions: _make_try(
                sessions, settings, registry, request, slug=slug, budget=_budget_usd(budget)
            ),
        )
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    production = result.production
    typer.echo(f"Saved {result.path}")
    typer.echo(f"This call: ${result.cost_usd:.4f}")
    typer.echo(_cost_lines(production, result.after)[0])


@try_app.command("still")
# Each parameter is a command-line option.
def try_still(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,
    prompt: Annotated[str | None, typer.Option(help="What the still shows.")] = None,
    prompt_file: Annotated[
        Path | None, typer.Option("--prompt-file", dir_okay=False, help="Read the prompt here.")
    ] = None,
    model: Annotated[
        str, typer.Option(help="The image model's key in models.yaml.")
    ] = "higgsfield_image",
    reference: Annotated[
        list[Path] | None,
        typer.Option(
            "--reference",
            help="A reference image, named @image_1, @image_2… in the prompt (repeatable). "
            "Only a reference-image model takes them.",
        ),
    ] = None,
    seed: Annotated[int | None, typer.Option(min=0, help="A take number or seed.")] = None,
    size: Annotated[str, typer.Option(callback=_size, help="WIDTHxHEIGHT.")] = "1920x1080",
    slug: Annotated[str, typer.Option(help=SLUG_HELP)] = DEFAULT_SLUG,
    budget: Annotated[
        str | None, typer.Option("--budget", callback=_budget, help=BUDGET_HELP)
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help=YES_HELP)] = False,
    offline: Annotated[bool, typer.Option("--offline", help=OFFLINE_HELP)] = False,
) -> None:
    """Make one still and save it in the production's images/ folder."""
    width, _, height = size.lower().partition("x")
    request = ImageRequest(
        model_key=model,
        prompt=_prompt_text(prompt, prompt_file),
        width=int(width),
        height=int(height),
        seed=seed,
        references=tuple(reference or ()),
    )
    _try(ctx, request, slug=slug, budget=budget, yes=yes, offline=offline)


@try_app.command("clip")
# Each parameter is a command-line option.
def try_clip(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,
    keyframe: Annotated[Path, typer.Option(dir_okay=False, help="The still the clip starts from.")],
    prompt: Annotated[str | None, typer.Option(help="How the clip moves.")] = None,
    prompt_file: Annotated[
        Path | None, typer.Option("--prompt-file", dir_okay=False, help="Read the prompt here.")
    ] = None,
    model: Annotated[
        str, typer.Option(help="The video model's key in models.yaml.")
    ] = "higgsfield_video",
    end_frame: Annotated[
        Path | None,
        typer.Option(
            "--end-frame", dir_okay=False, help="The clip's last frame, on a model that takes one."
        ),
    ] = None,
    seconds: Annotated[
        float, typer.Option(callback=_positive_seconds, help="The clip's length in seconds.")
    ] = 5.0,
    slug: Annotated[str, typer.Option(help=SLUG_HELP)] = DEFAULT_SLUG,
    budget: Annotated[
        str | None, typer.Option("--budget", callback=_budget, help=BUDGET_HELP)
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help=YES_HELP)] = False,
    offline: Annotated[bool, typer.Option("--offline", help=OFFLINE_HELP)] = False,
) -> None:
    """Make one clip from a keyframe and save it in the production's video/ folder."""
    request = VideoRequest(
        model_key=model,
        prompt=_prompt_text(prompt, prompt_file),
        duration_s=seconds,
        keyframe=keyframe,
        end_frame=end_frame,
    )
    _try(ctx, request, slug=slug, budget=budget, yes=yes, offline=offline)


# --- br retake (#147) ------------------------------------------------------------------


async def _retake(  # noqa: PLR0913  (the database, settings, config and the retake's five options)
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    config: PipelineConfig,
    slug: str,
    shots: Sequence[str],
    *,
    seed: int | None,
    prompt: str | None,
    notes: Sequence[str],
    references: Sequence[Path],
    make: bool,
) -> tuple[RetakePlan, RetakeResult | None]:
    """Plan the retake and, when `make`, make it: fakes offline, real adapters otherwise. The
    plan alone builds the fakes, so planning never sends anything."""
    async with httpx.AsyncClient() as http:
        setup = _retake_setup(sessions, settings, config, http, make=make)
        plan = await plan_retake(
            setup, slug, shots, seed=seed, prompt=prompt, notes=notes, references=references
        )
        return plan, (await run_retake(setup, plan) if make else None)


def _retake_setup(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    config: PipelineConfig,
    http: httpx.AsyncClient,
    *,
    make: bool,
) -> RunSetup:
    """A retake's run setup: fakes when offline or only planning, real adapters otherwise."""
    services = None
    run_settings = settings if make else settings.model_copy(update={"offline": True})
    if not run_settings.offline:
        ledger = PostgresCallLedger(sessions)
        services = Services(ledger=ledger, http=http, secrets=SecretStore.from_keychain())
    providers = build_providers(run_settings, services=services, registry=config.registry)
    return RunSetup(
        sessions,
        config.library_root,
        providers,
        config.brand,
        config.gates,
        config.registry,
        offline=run_settings.offline,
        brand_dir=config.brand_dir,
    )


async def _retake_subject(  # noqa: PLR0913  (the database, settings, config and three options)
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    config: PipelineConfig,
    slug: str,
    subject: str,
    *,
    seed: int | None,
    notes: Sequence[str],
    make: bool,
) -> tuple[SubjectRetakePlan, SubjectRetakeResult | None]:
    """Plan a subject retake and, when `make`, make it; planning alone sends nothing."""
    async with httpx.AsyncClient() as http:
        setup = _retake_setup(sessions, settings, config, http, make=make)
        plan = await plan_subject_retake(setup, slug, subject, seed=seed, notes=notes)
        return plan, (await run_subject_retake(setup, plan) if make else None)


def _check_retake_args(
    shots: Sequence[str], subject: str | None, *, prompt_file: bool, references: bool
) -> None:
    """Refuse a retake that names neither shots nor a subject, or mixes the two kinds."""
    if subject is None and not shots:
        raise _database_failed("name the shots to redo, or a subject with --subject")
    if subject is not None and shots:
        raise _database_failed(
            "--subject redoes the subject's reference and every shot that shows it: name shots "
            "or --subject, not both"
        )
    if subject is not None and (prompt_file or references):
        raise _database_failed(
            "--prompt-file and --reference edit a shot; use them without --subject"
        )


def _subject_retake_command(  # noqa: PLR0913  (the settings, config, slug and three options)
    settings: Settings,
    config: PipelineConfig,
    slug: str,
    subject: str,
    *,
    seed: int | None,
    notes: Sequence[str],
    yes: bool,
) -> None:
    """`br retake <slug> --subject NAME`: price the reference and its shots, confirm, make them."""
    url = str(settings.database_url)

    def stage(*, make: bool) -> tuple[SubjectRetakePlan, SubjectRetakeResult | None]:
        return _with_sessions(
            url,
            lambda sessions: _retake_subject(
                sessions, settings, config, slug, subject, seed=seed, notes=notes, make=make
            ),
        )

    try:
        plan, _ = stage(make=False)
        planned = estimate_subject_retake(
            config.registry, ResponseCache(settings.library_root / CACHE_DIR), plan
        )
    except REFUSALS as error:
        raise _database_failed(f"nothing was sent: {error}") from error
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    _confirm_retake(settings, slug, planned, yes=yes)
    try:
        _, result = stage(make=True)
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    if result is None:  # stage(make=True) always makes it
        raise _database_failed("the retake made nothing")
    folder = production_folder(settings.library_root, result.production)
    typer.echo(
        f"Retook the reference of {subject} (take {plan.reference_seed}): "
        f"{folder / result.reference.path}"
    )
    for shot_id, ref in result.files.items():
        typer.echo(f"Retook {shot_id} (take {plan.seeds[shot_id]}): {folder / ref.path}")
    typer.echo(f"Saved keyframes v{result.keyframes_version}; the next br run makes the clips.")
    typer.echo(f"This retake: ${result.after.total_usd - result.before.total_usd:.4f}")
    typer.echo(_cost_lines(result.production, result.after)[0])


def _confirm_retake(
    settings: Settings, slug: str, planned: Sequence[PlannedCall], *, yes: bool
) -> None:
    """Print a retake's estimate and, when it costs anything, ask before spending."""
    if settings.offline:
        typer.echo("Offline: fake providers, nothing to pay for.")
        return
    total = sum((call.cost_usd for call in planned), Decimal(0))
    call = planned[0]
    cached = " (cached)" if total == 0 else ""
    typer.echo(
        f"Estimate: {call.provider} {call.model}: {_count(len(planned), 'still')}, "
        f"${total:.4f}{cached}"
    )
    if total > 0:
        _ask_to_spend(total, slug, yes=yes)


@app.command("retake")
# Each parameter is a command-line argument or option.
def retake(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,
    slug: Annotated[str, typer.Argument(help="The production's slug, e.g. earth-rings.")],
    shots: Annotated[
        list[str] | None, typer.Argument(help="The shots to redo, e.g. sh1 sh5.")
    ] = None,
    subject: Annotated[
        str | None,
        typer.Option(
            "--subject",
            help="Redo this visual-note subject's reference still, as its note names it, and "
            "the still of every shot that shows it. Not with shots, --prompt-file or --reference.",
        ),
    ] = None,
    seed: Annotated[
        int | None, typer.Option(min=0, help="The take to ask for; the next one by default.")
    ] = None,
    prompt_file: Annotated[
        Path | None,
        typer.Option(
            "--prompt-file",
            dir_okay=False,
            help="Replace the shot's storyboard prompt with this file's text (one shot only).",
        ),
    ] = None,
    note: Annotated[
        list[str] | None,
        typer.Option(
            "--note",
            help="An instruction added to the end of the shot's prompt (repeatable; one shot "
            'only), e.g. "her face is the same olive green". It builds on the newest prompt, so a '
            "note already given stays. Not with --prompt-file. With --subject, it is added to "
            "the reference still's prompt for this take.",
        ),
    ] = None,
    reference: Annotated[
        list[Path] | None,
        typer.Option(
            "--reference",
            help="An extra reference image (repeatable), such as a layout to follow, sent "
            "after the look's own: name it @image_2 (or the next number) in the prompt.",
        ),
    ] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help=YES_HELP)] = False,
    offline: Annotated[bool, typer.Option("--offline", help=OFFLINE_HELP)] = False,
    brand: Annotated[
        Path, typer.Option("--brand", dir_okay=False, help="The brand bible.")
    ] = DEFAULT_BRAND_BIBLE,
) -> None:
    """Redo the stills of named shots before the clips: a new take, an edited prompt or a note.
    Or, with --subject, a recurring subject's reference still and every shot that shows it.

    The next `br run` makes the clips from the new stills. It prints the estimate and asks
    before spending.
    """
    shots = shots or []
    _check_retake_args(
        shots, subject, prompt_file=prompt_file is not None, references=bool(reference)
    )
    settings = _settings(ctx, offline=offline)
    try:
        bible = load_brand_bible(brand)
    except BrandBibleError as error:
        raise _problems_found(str(error), error.problems) from error
    config = PipelineConfig(settings.library_root, bible, load_gates(), load_models(), brand.parent)
    if subject is not None:
        notes = tuple(note or ())
        _subject_retake_command(settings, config, slug, subject, seed=seed, notes=notes, yes=yes)
        return
    prompt = _prompt_text(None, prompt_file) if prompt_file is not None else None
    url = str(settings.database_url)
    extras = tuple(reference or ())

    def stage(*, make: bool) -> tuple[RetakePlan, RetakeResult | None]:
        return _with_sessions(
            url,
            lambda sessions: _retake(
                sessions,
                settings,
                config,
                slug,
                shots,
                seed=seed,
                prompt=prompt,
                notes=tuple(note or ()),
                references=extras,
                make=make,
            ),
        )

    try:
        plan, _ = stage(make=False)
        planned = estimate_retake(
            config.registry, ResponseCache(settings.library_root / CACHE_DIR), plan
        )
    except REFUSALS as error:
        raise _database_failed(f"nothing was sent: {error}") from error
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    for number in unnamed_references(plan, len(extras)):
        typer.echo(
            f"warning: no prompt names @image_{number}, so the model may ignore that reference",
            err=True,
        )
    _confirm_retake(settings, slug, planned, yes=yes)
    try:
        _, result = stage(make=True)
    except BrStudioError as error:
        raise _database_failed(str(error)) from error
    if result is None:  # stage(make=True) always makes it
        raise _database_failed("the retake made nothing")
    folder = production_folder(settings.library_root, result.production)
    for shot_id, ref in result.files.items():
        typer.echo(f"Retook {shot_id} (take {plan.seeds[shot_id]}): {folder / ref.path}")
    saved = f"keyframes v{result.keyframes_version}"
    if result.storyboard_version is not None:
        saved += f" and storyboard v{result.storyboard_version}"
    typer.echo(f"Saved {saved}; the next br run makes the clips from them.")
    typer.echo(f"This retake: ${result.after.total_usd - result.before.total_usd:.4f}")
    typer.echo(_cost_lines(result.production, result.after)[0])


# --- br doctor ----------------------------------------------------------------------


def _doctor_table(results: list[CheckResult]) -> list[str]:
    """One row per check (name, status, detail), a `fix:` line under anything not OK, a summary."""
    width = max((len(result.name) for result in results), default=0) + 2
    lines: list[str] = []
    for result in results:
        lines.append(f"{result.name:<{width}}{result.status.upper():<6}{result.detail}")
        if result.hint and result.status in (Status.WARN, Status.FAIL):
            lines.append(f"{'':<{width + 6}}fix: {result.hint}")
    counts = {status: sum(r.status is status for r in results) for status in Status}
    warnings = _count(counts[Status.WARN], "warning")
    summary = f"{counts[Status.FAIL]} failed, {warnings}, {counts[Status.OK]} ok"
    if counts[Status.SKIP]:
        summary += f", {counts[Status.SKIP]} skipped"
    lines += ["", summary]
    return lines


def _doctor_json(results: list[CheckResult]) -> str:
    checks = [
        {"name": r.name, "status": r.status.value, "detail": r.detail, "hint": r.hint}
        for r in results
    ]
    return json.dumps({"ok": not any_failed(results), "checks": checks}, indent=2)


async def _doctor_results(settings: Settings, store: SecretStore) -> list[CheckResult]:
    """Run every check, with one HTTP client for the auth checks, closed afterwards."""
    async with httpx.AsyncClient() as http:
        return await run_checks(builtin_checks(settings, store, http))


@app.command("doctor")
def doctor(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the report as JSON.")] = False,
) -> None:
    """Check that this machine can run the pipeline. Exits 1 if any check fails."""
    results = asyncio.run(_doctor_results(_settings(ctx), SecretStore.from_keychain()))
    for line in [_doctor_json(results)] if as_json else _doctor_table(results):
        typer.echo(line)
    if any_failed(results):
        raise typer.Exit(code=1)


# --- br validate, br export-schemas -------------------------------------------------


def _problems_found(header: str, problems: Sequence[str]) -> typer.Exit:
    """Print `br: header:` and one `  - problem` line each on stderr; the caller raises the exit."""
    typer.echo(f"br: {header}:", err=True)
    for problem in problems:
        typer.echo(f"  - {problem}", err=True)
    return typer.Exit(code=1)


@app.command("demo")
def demo(ctx: typer.Context) -> None:
    """Run every fake provider once ($0, no network) and keep the files in a numbered folder."""
    settings = _settings(ctx)
    try:
        result = asyncio.run(run_offline_demo(settings))
    except BrStudioError as error:
        typer.echo(f"br: {error}", err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Offline demo written to {result.folder}")
    for path in result.files:
        typer.echo(f"  {path.relative_to(result.folder)}  ({path.stat().st_size:,} bytes)")


@app.command("validate")
def validate(
    kind: Annotated[
        str, typer.Argument(help=f"The artifact kind: {', '.join(sorted(ARTIFACTS))}.")
    ],
    path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, readable=True, help="The JSON file.")
    ],
) -> None:
    """Check a JSON file against an artifact contract. Exits 1 and lists the problems if invalid."""
    try:
        model = artifact_model(kind)
    except KeyError as error:
        raise typer.BadParameter(error.args[0], param_hint="KIND") from error
    contract = f"{kind} (schema {schema_version_of(model)})"
    try:
        model.model_validate_json(path.read_bytes())
    except ValidationError as error:
        header = f"{path} is not a valid {contract}"
        raise _problems_found(header, validation_problems(error)) from error
    typer.echo(f"{path} is a valid {contract}.")


@app.command("export-schemas", hidden=True)
def export_schemas(
    directory: Annotated[
        Path, typer.Argument(file_okay=False, help="Where the schema files go.")
    ] = Path("schemas"),
) -> None:
    """Write `<kind>.v<major>.json` for every contract and remove stale files (`make schemas`)."""
    changes = write_schemas(render_schemas(), directory)
    for name in (*changes.missing, *changes.changed):
        typer.echo(f"wrote {directory / name}")
    for name in changes.stale:
        typer.echo(f"removed {directory / name}")
    if not changes:
        typer.echo(f"{directory} is up to date.")


# --- br brand -----------------------------------------------------------------------


@brand_app.command("check")
def brand_check(
    path: Annotated[
        Path,
        typer.Argument(exists=True, dir_okay=False, readable=True, help="The brand bible."),
    ] = DEFAULT_BRAND_BIBLE,
) -> None:
    """Validate the brand bible and the files it refers to. Exits 1 and lists any problems."""
    try:
        bible = load_brand_bible(path)
    except BrandBibleError as error:
        raise _problems_found(str(error), error.problems) from error
    missing = missing_files(bible, path.parent)
    if missing:
        raise _problems_found(f"{path} refers to files that don't exist", missing)
    try:
        registry = load_models()
    except ModelRegistryError as error:
        raise _problems_found(str(error), error.problems) from error
    unfit = look_model_problems(bible, registry)
    if unfit:
        raise _problems_found(f"{path} names looks its models can't make", unfit)
    for warning in [*placeholder_warnings(bible), *reference_warnings(bible)]:
        typer.echo(f"warning: {warning}", err=True)
    typer.echo(f"{path} is a valid brand bible (schema {schema_version_of(BrandBible)}).")
