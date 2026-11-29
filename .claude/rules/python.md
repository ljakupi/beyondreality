---
paths:
  - "brstudio/**/*.py"
---
# Python code in `brstudio/`

- Python 3.12 features are welcome: `type` aliases, PEP 695 generics, `match`, `StrEnum`, `typing.Self`, `@override`.
- Public functions and classes get a one-line docstring saying *what* and *why*, not *how*.
- Prefer `Protocol` for seams (adapters, clients, clock, storage) so tests can pass fakes. Depend on the protocol, not the concrete class.
- Async I/O: `async def` all the way down for network calls. Never call `asyncio.run()` below the CLI layer. Use `asyncio.TaskGroup` for fan-out and a semaphore for provider concurrency limits.
- Subprocesses (FFmpeg, FFprobe) use `asyncio.create_subprocess_exec` or `subprocess.run` with an argument list, never `shell=True`, and always check the return code.
- Settings come from `brstudio/config/settings.py` (pydantic-settings). Don't read `os.environ` elsewhere.
- Money is `Decimal` with an explicit quantize. Durations are `float` seconds. Timestamps are timezone-aware UTC.
- No mutable default arguments, no wildcard imports, no relative imports beyond the current package.
- Keep functions under ~40 lines and modules under ~400. When a module grows past that, split it by responsibility.
