---
paths:
  - "tests/**/*.py"
  - "conftest.py"
---
# Tests

- Layout mirrors the package: `brstudio/providers/openai.py` → `tests/providers/test_openai.py`.
- Markers: `unit` (default, pure and fast), `integration` (Postgres, FFmpeg, filesystem), `live` (paid APIs; never run unless the user asks). Every live test sets a budget through the cost-ledger fixture.
- Fakes over mocks. Use the fake providers in `brstudio/providers/fakes/` (they ship in the package, ADR 0011), the test helpers in `tests/fakes/` (clock, ledger, keyring) and recorded `vcrpy` cassettes in `tests/cassettes/`. Use `unittest.mock` only where there's no seam, and patch where the name is looked up.
- Cassettes must never contain keys: configure `filter_headers=["authorization", "x-api-key", "xi-api-key"]` and scrub query-string tokens.
- Database tests run inside a transaction rolled back after each test, against a test database created by a session fixture.
- Media tests use the tiny generated clips in `tests/fixtures/media/` (a few frames, a second of audio). Never commit large binaries.
- Use `pytest.mark.parametrize` for tables of cases, `tmp_path` for files, and an injected clock for time.
- Assert on behaviour and outputs, not on private calls. One reason to fail per test.
- A bug fix starts with a failing test that reproduces it.
