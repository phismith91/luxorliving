# Bug Hunt Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix five confirmed defects in the integration, each pinned by a regression test.

**Architecture:** Five independent, local fixes. No new modules, no new dependencies, no config migration.

**Tech Stack:** Python 3.14, Home Assistant, pytest, pytest-asyncio (`asyncio_mode = "auto"`).

**Spec:** the Findings table below (result of the source audit on 2026-12-16, `main` at f1d955e).

## Findings (spec)

| # | Location | Defect | Required behaviour |
|---|---|---|---|
| 1 | `config_flow.py` `save_uploaded_lxp_file` | File key is `uploaded_file_id[:8]`, the timestamp prefix of a ULID. Uploads about 65 s apart share a file. | Every upload gets its own file. |
| 2 | `health_view.py` `get` | Reads entries from `hass.data`, where setup no longer stores them. `entries` is always empty. | Report each enabled config entry; a disconnected one makes the status `unhealthy`. |
| 3 | `__init__.py` `_on_sensor_discovered` | Mutates the nested dict of `entry.data` in place, so HA sees no change and does not save. | Every discovered sensor is persisted. |
| 4 | `lxp_parser.py` `LXPParser.parse` | Non-XML input raises `ParseError`, which the config flow does not catch. | Raises `ValueError`; the flow shows `invalid_lxp`. |
| 5 | `push_view.py` `post` | `hmac.compare_digest` on a non-ASCII `str` raises `TypeError` (HTTP 500, no auth needed). | HTTP 403. |

## Global Constraints

- Branch `fix/bughunt-findings`; never commit to `main`; merge only by PR.
- Never `git add -A` or `git add docs/`; stage the explicit paths listed in each task.
- Commit with `SKIP=prettier git commit ...` (the hook cannot install locally).
- Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- Test runs use `-m "not enable_socket"`.
- All paths below are relative to the repo root; source files live in `custom_components/luxor_living/`.

## Review Focus

- A header holding undecodable bytes (surrogate escapes) must give 403, not 500 (test in Task 5).
- A disabled config entry must not turn health `unhealthy` (test in Task 2).
- An entry whose setup is still retrying must show as not connected (test in Task 2).
- An empty upload must give `invalid_lxp` (test in Task 4).
- Existing entries keep their stored LXP path after the update; no migration (Task 1 changes only new uploads).

## Out of scope

Other audit notes (push client reconnect loop, `push_ws_url` redaction, non-object JSON body, HMAC replay, login network errors, QA comment workflow). Old uploaded files are not cleaned up.

---

### Task 0: Branch and test environment

- [ ] **Step 1: Create the branch and commit this plan**

```bash
git switch -c fix/bughunt-findings
git add docs/superpowers/plans/2026-12-16-bughunt-fixes.md
SKIP=prettier git commit -m "docs: plan for bug hunt fixes"
```

- [ ] **Step 2: Build a venv outside the repo** (`.venv` and `venv` have no pytest or xknx)

```bash
uv venv --python 3.14 ~/.cache/luxor-venv
VIRTUAL_ENV=~/.cache/luxor-venv uv pip install -e ".[dev]" "xknx>=3.13.0" "defusedxml>=0.7.1"
```

- [ ] **Step 3: Record the baseline**

Run: `~/.cache/luxor-venv/bin/python -m pytest tests/ -q -m "not enable_socket"`
Expected: all pass. If not, note the failures before changing code.

In the tasks below, `pytest` means `~/.cache/luxor-venv/bin/python -m pytest`.

---

### Task 1: Unique upload file names

**Files:**
- Modify: `custom_components/luxor_living/config_flow.py:54-63`
- Test: `tests/test_config_flow.py`

- [ ] **Step 1: Write the failing test**

```python
def test_uploads_with_same_timestamp_prefix_get_own_files():
    hass = MagicMock()
    hass.config.path = lambda p: p
    with (
        patch("custom_components.luxor_living.config_flow.process_uploaded_file"),
        patch("custom_components.luxor_living.config_flow.shutil.copy"),
    ):
        first = save_uploaded_lxp_file(hass, "01a27fe2d408a07978519f6c13903afa")
        second = save_uploaded_lxp_file(hass, "01a27fe2dbd8f45d00e1efe850dc3bd5")
    assert first != second
```

Import `save_uploaded_lxp_file` from `custom_components.luxor_living.config_flow`.

- [ ] **Step 2:** Run `pytest tests/test_config_flow.py -k timestamp_prefix -v`. Expected: FAIL on `first != second`.
- [ ] **Step 3:** In `save_uploaded_lxp_file` use `key=uploaded_file_id` (the whole id).
- [ ] **Step 4:** Run `pytest tests/test_config_flow.py -q`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add custom_components/luxor_living/config_flow.py tests/test_config_flow.py
SKIP=prettier git commit -m "fix: keep LXP uploads from overwriting each other"
```

---

### Task 2: Health endpoint reads config entries

**Files:**
- Modify: `custom_components/luxor_living/health_view.py:48-116`
- Test: `tests/test_health_check.py`

**Interfaces:**
- Consumes: `IntegrationState.knx_gateway`, `IntegrationState.mapper`; `entry.data["discovered_sensors"]`.
- Produces: unchanged JSON shape.

- [ ] **Step 1: Point the fixture at real storage** (the old `hass.data` fixture hid the bug)

```python
    @pytest.fixture
    def mock_hass(self):
        hass = MagicMock()
        hass.data = {"luxor_living": {"_health_registered": True}}
        mapper = MagicMock()
        mapper.entities = [MagicMock(), MagicMock()]
        gateway = MagicMock()
        gateway.is_connected.return_value = True
        gateway.simulation_mode = False
        gateway._known_addresses = {"1/1/1", "1/1/2"}
        gateway.get_traffic_stats.return_value = {"reads_last_minute": 2, "writes_last_minute": 1}
        entry = MagicMock()
        entry.entry_id = "entry_1"
        entry.disabled_by = None
        entry.data = {"discovered_sensors": {"addr1": {}, "addr2": {}}}
        entry.runtime_data = IntegrationState(
            mapper=mapper, config={}, overrides={}, knx_gateway=gateway, entry=entry
        )
        hass.config_entries.async_entries.return_value = [entry]
        return hass
```

In the `unhealthy` and `simulation_mode` tests get the gateway from `mock_hass.config_entries.async_entries.return_value[0].runtime_data.knx_gateway`. In `no_entries` set `async_entries.return_value = []`. Add:

```python
    @pytest.mark.asyncio
    async def test_disabled_entry_is_ignored(self, health_view, mock_hass):
        entry = mock_hass.config_entries.async_entries.return_value[0]
        entry.disabled_by = "user"
        data = json.loads((await health_view.get(MagicMock())).body)
        assert data["entries"] == {}
        assert data["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_entry_without_runtime_data_is_unhealthy(self, health_view, mock_hass):
        entry = mock_hass.config_entries.async_entries.return_value[0]
        entry.runtime_data = None
        data = json.loads((await health_view.get(MagicMock())).body)
        assert data["entries"]["entry_1"]["connected"] is False
        assert data["status"] == "unhealthy"
```

- [ ] **Step 2:** Run `pytest tests/test_health_check.py -v`. Expected: the entry tests FAIL (`KeyError: 'entry_1'`).
- [ ] **Step 3:** Loop over `self.hass.config_entries.async_entries(DOMAIN)`, skip `entry.disabled_by`, read `getattr(entry, "runtime_data", None)`, its `knx_gateway` and `mapper`, and `entry.data.get("discovered_sensors", {})`. Keep defaults when state or gateway is missing. Remove the unused `DATA_KNX_GATEWAY` import and `domain_data`.
- [ ] **Step 4:** Run `pytest tests/test_health_check.py tests/test_init_view_registration.py -q`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add custom_components/luxor_living/health_view.py tests/test_health_check.py
SKIP=prettier git commit -m "fix: health endpoint reports the configured entries"
```

---

### Task 3: Persist every discovered sensor

**Files:**
- Modify: `custom_components/luxor_living/__init__.py:241-245`
- Test: `tests/test_init_setup_retry.py` (reuses `_make_hass`, `_make_entry`)

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.asyncio
async def test_discovered_sensor_is_saved_as_changed_data():
    """HA only saves when the new data differs from the old data."""
    hass = _make_hass()
    hass.async_create_task = MagicMock(side_effect=lambda c: getattr(c, "close", lambda: None)())
    entry = _make_entry()
    entry.data["discovered_sensors"] = {"1/1/1": {"address": "1/1/1"}}

    gateway = MagicMock()
    gateway.async_setup = AsyncMock(return_value=False)

    with (
        patch("custom_components.luxor_living.Path") as mock_path,
        patch(
            "custom_components.luxor_living.LXPParser.parse_cached",
            new=AsyncMock(return_value=MagicMock()),
        ),
        patch("custom_components.luxor_living.EntityMapper") as mock_mapper,
        patch("custom_components.luxor_living.LuxorKNXGateway", return_value=gateway),
    ):
        mock_path.return_value.expanduser.return_value.exists.return_value = True
        mock_mapper.return_value.entities = []
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)

    on_discovered = gateway.register_discovery_callback.call_args.args[0]
    on_discovered({"address": "2/2/2"})

    saved = hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert set(saved["discovered_sensors"]) == {"1/1/1", "2/2/2"}
    assert saved != entry.data
```

- [ ] **Step 2:** Run `pytest tests/test_init_setup_retry.py -v`. Expected: the new test FAILS on `saved != entry.data`.
- [ ] **Step 3:** Build `new_data` without touching the old nested dict: `{**entry.data, "discovered_sensors": {**entry.data.get("discovered_sensors", {}), sensor_info["address"]: sensor_info}}`.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add custom_components/luxor_living/__init__.py tests/test_init_setup_retry.py
SKIP=prettier git commit -m "fix: persist all auto-discovered sensors"
```

---

### Task 4: Invalid XML raises ValueError

**Files:**
- Modify: `custom_components/luxor_living/lxp_parser.py:322`
- Test: `tests/test_lxp_parser.py`

**Interfaces:**
- Produces: `LXPParser.parse()` raises `ValueError` for unreadable XML; `config_flow` already maps it to `invalid_lxp`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("content", ["not xml", ""])
async def test_non_xml_file_raises_value_error(tmp_path, content):
    path = tmp_path / "broken.lxp"
    path.write_text(content)
    with pytest.raises(ValueError):
        await LXPParser(path).parse()
```

Also add `import pytest` and `LXPParser` to the imports of that file (it only imports `LXPCache` today).

- [ ] **Step 2:** Run `pytest tests/test_lxp_parser.py -k non_xml -v`. Expected: FAIL with `ParseError`.
- [ ] **Step 3:** Wrap the `ET.parse` call: `except ET.ParseError as err: raise ValueError(f"Not a valid LXP (XML) file: {self.file_path.name}") from err`.
- [ ] **Step 4:** Run `pytest tests/test_lxp_parser.py tests/test_lxp_parser_extended.py tests/test_config_flow.py tests/e2e -q -m "not enable_socket"`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add custom_components/luxor_living/lxp_parser.py tests/test_lxp_parser.py
SKIP=prettier git commit -m "fix: report invalid LXP files in the config flow"
```

---

### Task 5: Push auth compares bytes

**Files:**
- Modify: `custom_components/luxor_living/push_view.py:83,92,111`
- Test: `tests/test_push_view.py`

**Interfaces:**
- Produces: `_matches(given: str, expected: str) -> bool` in `push_view.py`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("bad", ["é", "\udcff"])
@pytest.mark.parametrize(
    "method,header,prefix",
    [
        ("token", "X-LUXOR-PUSH-TOKEN", ""),
        ("bearer", "Authorization", "Bearer "),
        ("hmac", "X-LUXOR-PUSH-SIGNATURE", ""),
    ],
)
async def test_push_view_rejects_non_ascii_header(method, header, prefix, bad):
    entry = MagicMock()
    entry.data = {"push_auth_method": method, "push_token": "secret"}
    entry.options = {}
    entry.runtime_data = IntegrationState(
        mapper=MagicMock(), config={}, overrides={}, entry=entry
    )
    hass = MagicMock()
    hass.config_entries.async_get_entry.return_value = entry
    req = MagicMock()
    req.json = AsyncMock(return_value={"entry_id": "x", "address": "1/2/3", "value": True})
    req.headers = {header: prefix + bad}

    resp = await LuxorLivingPushView(hass).post(req)

    assert resp.status == 403
```

- [ ] **Step 2:** Run `pytest tests/test_push_view.py -k non_ascii -v`. Expected: 6 FAIL with `TypeError`.
- [ ] **Step 3:** Add `_matches`: `hmac.compare_digest` on both values encoded with `.encode("utf-8", "surrogateescape")`. Use it at all three call sites.
- [ ] **Step 4:** Run `pytest tests/test_push_view.py -q`. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add custom_components/luxor_living/push_view.py tests/test_push_view.py
SKIP=prettier git commit -m "fix: answer 403 to non-ASCII push credentials"
```

---

### Task 6: Changelog and full gate

**Files:**
- Modify: `CHANGELOG.md` (section `## [Unreleased]`)

- [ ] **Step 1:** Add under `## [Unreleased]`:

```markdown
### Fixed

- A second LXP upload shortly after the first no longer overwrites the stored file.
- The health endpoint lists the configured gateways and reports a disconnected one.
- All auto-discovered sensors are saved, not only the first.
- Uploading a file that is not XML shows "invalid LXP file" instead of an unknown error.
- The push endpoint answers 403, not 500, to non-ASCII credentials.
```

- [ ] **Step 2:** Run `pytest tests/ -q -m "not enable_socket"`. Expected: no failures beyond the Task 0 baseline.
- [ ] **Step 3:** Run `SKIP=prettier ~/.cache/luxor-venv/bin/pre-commit run --from-ref main --to-ref HEAD`. Expected: all hooks pass.
- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md
SKIP=prettier git commit -m "docs: changelog for bug hunt fixes"
```

Push and PR only after the maintainer says so.
