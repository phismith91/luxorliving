# Developer Guide — LUXORliving KNX Integration

**Audience:** Contributors who want to develop, test, or extend the integration.
Assumes familiarity with Python, Home Assistant custom integrations, and basic
KNX concepts.

---

## Architecture Overview

The integration follows the HA coordinator pattern. Key components:

| File / Module                                                         | Responsibility                                                                                                               |
| --------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `config_flow.py`                                                      | Setup wizard, reconfigure, options flow (sections: standard + push webhook)                                                  |
| `coordinator.py`                                                      | HA DataUpdateCoordinator — passive state cache; states arrive as KNX telegrams, `scan_interval` is only its refresh interval |
| `knx_gateway.py`                                                      | KNX/IP tunneling/routing connection, REST login, telegram send/receive, session refresh and recovery                         |
| `rest_client.py`                                                      | BAOS REST API client (login, enable/disable tunneling)                                                                       |
| `circuit_breaker.py`                                                  | Circuit breaker around tunneling setup and the connection                                                                    |
| `platform_detector.py`                                                | Role → platform, unit and device class                                                                                       |
| `override_handler.py`, `overrides.py`                                 | Optional overrides file                                                                                                      |
| `health_view.py`                                                      | HA HTTP view for `/api/luxor_living/health`                                                                                  |
| `repairs.py`                                                          | Repair flow for rejected credentials                                                                                         |
| `entity_mapper.py`                                                    | Parses LXP file → maps datapoints → creates HA entity definitions                                                            |
| `lxp_parser.py`                                                       | XML parser for `.lxp` project files (uses defusedxml)                                                                        |
| `push_view.py`                                                        | HA HTTP view for `/api/luxor_living/push` webhook                                                                            |
| `push_client.py`                                                      | WebSocket client connecting to external forwarder                                                                            |
| `diagnostics.py`                                                      | HA diagnostics API handler                                                                                                   |
| `__init__.py`                                                         | Integration setup/teardown, runtime_data wiring                                                                              |
| `light.py`, `cover.py`, `climate.py`, `sensor.py`, `binary_sensor.py` | The five platforms                                                                                                           |

For the full architecture diagram and design decisions see:

- [Architecture Overview](ARCHITECTURE_OVERVIEW.md) — component diagram, data
  flows, design rationale
- [Architecture Decisions](ARCHITECTURE_DECISION.md) — historical record
  (German): why tunneling needs a REST login

---

## Development Environment Setup

```bash
# Clone the repo
git clone git@github.com:phismith91/luxorliving.git
cd luxorliving

# Create virtual environment
python3 -m venv .venv  # Python 3.13 or newer; CI uses 3.14
source .venv/bin/activate

# Install all dependencies
pip install -e ".[dev]"
# Optional: install mutation testing tooling
pip install -e ".[mutation]"

# Install pre-commit hooks
pre-commit install
```

---

## Branching Model

| Branch prefix    | Purpose                   | Target    |
| ---------------- | ------------------------- | --------- |
| `main`           | Stable, release-ready     | —         |
| `feature/<name>` | New features              | PR → main |
| `fix/<name>`     | Bug fixes                 | PR → main |
| `hotfix/<name>`  | Critical production fixes | PR → main |

**Rules:**

- Never push directly to `main`
- All merges go through a PR with CI green
- GitHub branch protection requires the four checks to be green and all review
  threads to be resolved; it requires no approving review
- Pre-commit hooks must pass before every commit

See [Branch Protection](BRANCH_PROTECTION.md) for the enforced GitHub settings.
Pull request rules (scope, titles, review, releases) are in
[CONTRIBUTING.md](../CONTRIBUTING.md).

---

## Pre-commit Hooks

The following checks run on every commit:

| Hook            | Tool       | What it checks                        |
| --------------- | ---------- | ------------------------------------- |
| Code formatting | `black`    | Consistent code style                 |
| Import order    | `isort`    | Sorted imports                        |
| Linting         | `flake8`   | PEP 8 violations, unused imports      |
| Security        | `bandit`   | Common security anti-patterns         |
| Markdown/YAML   | `prettier` | Formatting of docs and workflow files |
| Whitespace      | built-in   | Trailing spaces, EOF newlines         |
| Merge conflicts | built-in   | Leftover conflict markers             |

Run all hooks manually:

```bash
pre-commit run --all-files
```

---

## Running Tests

```bash
# Full test suite (excludes socket tests for local runs)
python -m pytest tests/ -m "not enable_socket" -v

# With coverage
python -m pytest tests/ --cov=custom_components/luxor_living --cov-report=xml -m "not enable_socket"

# Single test file
python -m pytest tests/test_config_flow.py -v

# Fast mode (pre-push check)
make pre-push

# Mutation testing (manual / on-demand)
make mutation
```

The suite has more than a thousand tests. Run
`python -m pytest tests/ --collect-only -q` for the current number. Categories:

| Category    | Files                                                              | What's tested                                                          |
| ----------- | ------------------------------------------------------------------ | ---------------------------------------------------------------------- |
| Unit        | `test_entity_mapper*.py`, `test_lxp_*.py`                          | Parser, mapper logic                                                   |
| Integration | `test_config_flow.py`, `test_options_flow.py`                      | Config/options flow                                                    |
| Platform    | `test_light.py`, `test_cover.py`, etc.                             | Entity behavior per platform                                           |
| Feature     | `test_push_*.py`, `test_circuit_breaker.py`, `test_diagnostics.py` | Push webhook, breaker, diagnostics                                     |
| E2E         | `tests/e2e/`, `test_e2e_consent.py`, `test_integration.py`         | LXP-to-entities device matrix with golden files, integration lifecycle |
| Fuzz        | `tests/e2e/`                                                       | Malformed LXP files against the importer                               |

See [Testing Guide](TESTS.md) for test-writing guidelines and CI details.

---

## CI/CD

Main workflows in `.github/workflows/` (the others are `pre-commit.yml`,
`validate.yml`, `security.yml`, `qa_matrix.yml`, `release_checks.yml`,
`dependabot.yml`, `e2e_consent.yml` and `ha-release-check.yml`):

**`ci-cd.yml`** — runs on every PR and push to `main`:

1. Install dependencies
2. Run `pytest` with coverage (`--cov=custom_components/luxor_living`)
3. Upload coverage to Codecov (token: `CODECOV_TOKEN` secret)
4. On merge to `main`: the CI writes the test count to `tests.json` on the
   unprotected `badges` branch; the README badge reads it (shields.io endpoint
   badge). Nothing is committed to `main`

**`release.yml`** — triggered by pushing a version tag:

1. Validate `manifest.json` version matches the tag base version
2. Build the integration ZIP
3. Validate ZIP structure (HACS-compatible)
4. Create GitHub release (pre-release if tag contains `-rc`, `-beta`, `-alpha`)

**`mutation.yml`** — runs scheduled or manual mutation testing with `mutmut`
against the smoke test subset to catch weak assertions that coverage alone can
miss.

---

## Release Process

Releases go through a release pull request, a release candidate tag
(`vX.Y.Z-rc.N`) and then the stable tag `vX.Y.Z`. Pushing a tag starts
`release.yml`, which builds the zip and publishes the release. See
[Release Operations](RELEASE_OPERATIONS.md) for the steps.

---

## Adding a New Platform

1. Create `custom_components/luxor_living/<platform>.py` following the pattern
   of `light.py`
2. Register the platform in `__init__.py` via `PLATFORMS`
3. Add entity mapping logic in `entity_mapper.py` (new `EntityType` and DPT
   mapping)
4. Add LXP role detection in `lxp_parser.py` if needed
5. Write tests in `tests/test_<platform>.py`
6. Update `REFERENCE.md` with the new platform entry

---

## Key Design Decisions

- **REST for authentication, KNX/IP for everything else:** The BAOS REST API
  logs in and enables tunneling. State and commands use KNX/IP.
- **Telegrams instead of polling:** Entities read their status address once and
  then follow telegrams. The coordinator is a passive cache; `scan_interval`
  only sets its refresh interval.
- **LXP over ETS:** The integration uses LXP project files (LUXORPlug export),
  not ETS project files — simpler structure, same group address data.
- **Circuit breaker:** Protects against gateway downtime without filling HA logs
  with timeouts.
- **No hardcoded versions:** HA version constraints are managed in `hacs.json`
  and CI matrix only.

For full rationale see [Architecture Decisions](ARCHITECTURE_DECISION.md).

---

## Security Guidelines

- **Never commit credentials** — passwords, tokens, or API keys
- If credentials are accidentally committed: revoke and rotate the credential
  immediately, then remove it through a pull request (`main` accepts no force
  pushes)
- See [SECURITY.md](../SECURITY.md) for the vulnerability reporting process

---

## Further Reading

- [Architecture Overview](ARCHITECTURE_OVERVIEW.md)
- [Architecture Decisions](ARCHITECTURE_DECISION.md)
- [Testing Guide](TESTS.md)
- [Release Operations](RELEASE_OPERATIONS.md)
- [Full Reference](REFERENCE.md)
