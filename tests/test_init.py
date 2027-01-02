"""Tests for the top-level ``custom_components.tankstellen_austria`` setup.

Covers the surface ``__init__.py`` exposes that isn't exercised by the
config-flow or coordinator tests:

* the ``tankstellen_austria/card_version`` WebSocket command,
* ``async_unload_entry`` happy path,
* ``JSModuleRegistration`` static-path + Lovelace-resource branches,
* ``async_remove_entry`` deleting the entry's Repairs issue.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
from http import HTTPStatus
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.tankstellen_austria import async_remove_entry, card_registration
from custom_components.tankstellen_austria.card_registration import (
    JSModuleRegistration,
)
from custom_components.tankstellen_austria.const import (
    CARD_URL,
    CARD_VERSION,
    DOMAIN,
)

from .conftest import BASE_ENTRY_DATA, MOCK_STATION


def _make_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data=BASE_ENTRY_DATA,
        options={},
        title="Test",
        unique_id="48.148_16.515",
    )


# ---------------------------------------------------------------------
# WebSocket command
# ---------------------------------------------------------------------


async def test_websocket_card_version_returns_const(hass: HomeAssistant) -> None:
    """The WebSocket command echoes the bundled card version.

    Without this assertion, a typo in either ``send_result`` or the
    payload key would break the frontend's drift detector silently —
    the reload-banner loop would re-emerge.

    We invoke the inner async handler directly via its wrapped attribute
    rather than spinning up the real ``http`` + ``websocket_api`` stack —
    the latter leaves daemon threads behind that fail the
    ``pytest-homeassistant`` thread-leak teardown check.
    The ``send_result`` payload is the contract; the dispatch wrapper is
    HA-owned and not what we're guarding here.
    """
    from custom_components.tankstellen_austria import _websocket_card_version

    # _websocket_card_version is wrapped by websocket_api.async_response;
    # the underlying coroutine is exposed on the wrapper as a closure cell.
    inner = _websocket_card_version.__wrapped__  # type: ignore[attr-defined]

    connection = MagicMock()
    connection.send_result = MagicMock()
    msg = {"id": 7, "type": "tankstellen_austria/card_version"}

    await inner(hass, connection, msg)

    connection.send_result.assert_called_once_with(7, {"version": CARD_VERSION})


async def test_websocket_api_status_reports_maintenance(hass: HomeAssistant) -> None:
    """The card's status command mirrors the install-wide maintenance window.

    Called directly for the same thread-leak reason as the card_version test.
    """
    from custom_components.tankstellen_austria import _websocket_api_status
    from custom_components.tankstellen_austria.const import DOMAIN_MAINTENANCE_KEY
    from custom_components.tankstellen_austria.coordinator import MaintenanceWindow

    inner = _websocket_api_status.__wrapped__  # type: ignore[attr-defined]
    msg = {"id": 8, "type": "tankstellen_austria/api_status"}

    connection = MagicMock()
    await inner(hass, connection, msg)
    connection.send_result.assert_called_once_with(8, {"maintenance": False})

    now = dt_util.utcnow()
    hass.data.setdefault(DOMAIN, {})[DOMAIN_MAINTENANCE_KEY] = MaintenanceWindow(
        since=now, next_probe=now
    )
    connection = MagicMock()
    await inner(hass, connection, msg)
    connection.send_result.assert_called_once_with(8, {"maintenance": True})


# ---------------------------------------------------------------------
# async_unload_entry
# ---------------------------------------------------------------------


async def test_async_unload_entry_returns_true(hass: HomeAssistant) -> None:
    """Setup → unload leaves the entry NOT_LOADED, no exceptions."""
    from homeassistant.config_entries import ConfigEntryState

    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch(
        "custom_components.tankstellen_austria.coordinator.TankstellenCoordinator._fetch",
        new_callable=AsyncMock,
        return_value=[MOCK_STATION],
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED


# ---------------------------------------------------------------------
# JSModuleRegistration — Lovelace-resource branches
# ---------------------------------------------------------------------


def _stub_static(hass: HomeAssistant) -> AsyncMock:
    """Replace ``hass.http.async_register_static_paths`` with an AsyncMock."""
    static = AsyncMock()
    hass.http = MagicMock(spec_set=("async_register_static_paths",))
    hass.http.async_register_static_paths = static
    return static


def _build_lovelace(
    items: list[dict[str, Any]],
    *,
    storage_attr: str = "resource_mode",
    mode: str = "storage",
) -> MagicMock:
    """Build a fake Lovelace store exposing the surface JSModuleRegistration needs.

    ``storage_attr`` selects which LovelaceData attribute carries the mode
    string (HA ≥ 2026.2 uses ``resource_mode``; HA ≤ 2026.1 uses ``mode``).
    Picking the right one per-test keeps the duck-typed check honest.
    """
    resources = MagicMock()
    resources.async_get_info = AsyncMock()
    resources.async_items = MagicMock(return_value=list(items))
    resources.async_create_item = AsyncMock()
    resources.async_update_item = AsyncMock()
    resources.async_delete_item = AsyncMock()
    # spec_set to whichever attribute we want present so the duck check
    # really probes the chosen branch (the other attribute simply isn't
    # there on this fake object).
    lovelace = MagicMock(spec_set=(storage_attr, "resources"))
    setattr(lovelace, storage_attr, mode)
    lovelace.resources = resources
    return lovelace


@pytest.fixture
def _disable_card_path_skip():
    """Override the autouse ``mock_card_path`` fixture so card_path.is_file() returns True.

    The autouse fixture in conftest.py forces ``is_file`` to False for any
    path containing ``tankstellen-austria-card.js`` so the integration setup
    skips static-path registration. These tests want the opposite — the
    happy path through ``JSModuleRegistration``.
    """
    with patch("pathlib.Path.is_file", return_value=True):
        yield


async def test_register_card_creates_resource_when_absent(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """Storage-mode + no existing resource → async_create_item is called once."""
    static = _stub_static(hass)
    lovelace = _build_lovelace([])
    hass.data["lovelace"] = lovelace

    registration = JSModuleRegistration(hass)
    await registration.async_register_path()
    await registration.async_register()

    static.assert_awaited_once()
    lovelace.resources.async_create_item.assert_awaited_once()
    created = lovelace.resources.async_create_item.await_args.args[0]
    assert created["url"] == f"{CARD_URL}?v={CARD_VERSION}"
    assert created["res_type"] == "module"


async def test_register_card_updates_outdated_resource(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """An existing resource with a stale ?v=… is upserted to the current version."""
    _stub_static(hass)
    stale = {"id": "abc", "url": f"{CARD_URL}?v=0.0.0", "res_type": "module"}
    lovelace = _build_lovelace([stale])
    hass.data["lovelace"] = lovelace

    await JSModuleRegistration(hass).async_register()

    lovelace.resources.async_update_item.assert_awaited_once_with(
        "abc",
        {"res_type": "module", "url": f"{CARD_URL}?v={CARD_VERSION}"},
    )
    lovelace.resources.async_create_item.assert_not_awaited()


async def test_register_card_skips_when_already_current(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """Existing resource matching ``CARD_URL?v=CARD_VERSION`` → no writes."""
    _stub_static(hass)
    current = {
        "id": "abc",
        "url": f"{CARD_URL}?v={CARD_VERSION}",
        "res_type": "module",
    }
    lovelace = _build_lovelace([current])
    hass.data["lovelace"] = lovelace

    await JSModuleRegistration(hass).async_register()

    lovelace.resources.async_update_item.assert_not_awaited()
    lovelace.resources.async_create_item.assert_not_awaited()


async def test_register_card_noop_in_yaml_mode(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """YAML-mode Lovelace must not be mutated — user manages the resource."""
    _stub_static(hass)
    lovelace = _build_lovelace([], mode="yaml")
    hass.data["lovelace"] = lovelace

    await JSModuleRegistration(hass).async_register()

    lovelace.resources.async_create_item.assert_not_awaited()
    lovelace.resources.async_update_item.assert_not_awaited()


async def test_register_card_storage_via_legacy_mode_attr(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """HA ≤ 2026.1 exposes the storage flag via ``mode`` (not ``resource_mode``).

    The duck-typed _is_storage_mode() must read whichever attribute is
    present. Without this test, a regression that hard-codes one of the
    two attribute names would silently break legacy HA installs.
    """
    _stub_static(hass)
    lovelace = _build_lovelace([], storage_attr="mode")
    hass.data["lovelace"] = lovelace

    await JSModuleRegistration(hass).async_register()

    lovelace.resources.async_create_item.assert_awaited_once()


async def test_register_card_warns_when_card_missing(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A missing card JS file logs a warning and returns before mutating Lovelace.

    Uses the autouse ``mock_card_path`` fixture from conftest.py which
    already forces ``is_file`` False for the card filename — perfect for
    this test, hostile for the others which override it.
    """
    _stub_static(hass)
    lovelace = _build_lovelace([])
    hass.data["lovelace"] = lovelace

    caplog.clear()
    with caplog.at_level("WARNING"):
        await JSModuleRegistration(hass).async_register()

    assert any("Card JS not found" in rec.message for rec in caplog.records), (
        "expected warning when card JS file is missing"
    )
    lovelace.resources.async_create_item.assert_not_awaited()
    lovelace.resources.async_update_item.assert_not_awaited()


async def test_register_card_delete_recreate_when_update_fails(
    hass: HomeAssistant, _disable_card_path_skip
) -> None:
    """If async_update_item raises, the code falls back to delete+recreate.

    Some HA versions raise on update for resources they don't own; the
    integration must still leave a current resource in place.
    """
    _stub_static(hass)
    stale = {"id": "abc", "url": f"{CARD_URL}?v=0.0.0", "res_type": "module"}
    lovelace = _build_lovelace([stale])
    lovelace.resources.async_update_item.side_effect = RuntimeError("not supported")
    hass.data["lovelace"] = lovelace

    await JSModuleRegistration(hass).async_register()

    lovelace.resources.async_delete_item.assert_awaited_once_with("abc")
    lovelace.resources.async_create_item.assert_awaited_once_with(
        {"res_type": "module", "url": f"{CARD_URL}?v={CARD_VERSION}"}
    )


# HA reads the stored resource list when a client first asks for it, so at
# the end of a start it usually isn't loaded. These run against HA's own
# collection, with the read made slow enough to overlap.


def _stored_lovelace(
    hass: HomeAssistant, hass_storage: dict[str, Any], *urls: str
) -> ResourceStorageCollection:
    """Install HA's own resource collection over a stored, still unread list."""
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "minor_version": 1,
        "key": "lovelace_resources",
        "data": {
            "items": [
                {"id": f"id{index}", "url": url, "type": "module"}
                for index, url in enumerate(urls)
            ]
        },
    }
    resources = ResourceStorageCollection(hass, MagicMock())
    read = resources.store._async_load

    async def _slow_read() -> Any:
        await asyncio.sleep(0.01)
        return await read()

    resources.store._async_load = _slow_read  # type: ignore[method-assign]
    lovelace = MagicMock(spec_set=("resource_mode", "resources"))
    lovelace.resource_mode = "storage"
    lovelace.resources = resources
    hass.data["lovelace"] = lovelace
    return resources


def _sibling_registration(monkeypatch: pytest.MonkeyPatch, url: str) -> ModuleType:
    """Load card_registration.py a second time, as another integration would."""
    name = f"{card_registration.__name__}_sibling"
    spec = importlib.util.spec_from_file_location(name, card_registration.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "CARD_URL", url)
    return module


async def test_register_card_loads_the_stored_list(
    hass: HomeAssistant, hass_storage: dict[str, Any], _disable_card_path_skip
) -> None:
    """The first page opened after an update already gets the new URL."""
    _stub_static(hass)
    resources = _stored_lovelace(
        hass, hass_storage, f"{CARD_URL}?v=0.0.0", "/other/card.js?v=1"
    )

    await JSModuleRegistration(hass).async_register()

    assert [item["url"] for item in resources.async_items()] == [
        f"{CARD_URL}?v={CARD_VERSION}",
        "/other/card.js?v=1",
    ]


async def test_register_card_keeps_a_sibling_update(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    _disable_card_path_skip,
) -> None:
    """Two integrations registering at the same moment both keep their URL."""
    _stub_static(hass)
    sibling_url = "/sibling/card.js"
    resources = _stored_lovelace(
        hass, hass_storage, f"{CARD_URL}?v=0.0.0", f"{sibling_url}?v=0.0.0"
    )
    sibling = _sibling_registration(monkeypatch, sibling_url)

    await asyncio.gather(
        JSModuleRegistration(hass).async_register(),
        sibling.JSModuleRegistration(hass).async_register(),
    )

    assert [item["url"] for item in resources.async_items()] == [
        f"{CARD_URL}?v={CARD_VERSION}",
        f"{sibling_url}?v={CARD_VERSION}",
    ]


# ---------------------------------------------------------------------
# async_remove_entry
# ---------------------------------------------------------------------


async def test_remove_entry_deletes_lovelace_resource_when_last(
    hass: HomeAssistant,
) -> None:
    """Removing the last entry deletes the integration's Lovelace resource."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    existing = {
        "id": "abc",
        "url": f"{CARD_URL}?v={CARD_VERSION}",
        "res_type": "module",
    }
    lovelace = _build_lovelace([existing])
    hass.data["lovelace"] = lovelace

    await async_remove_entry(hass, entry)

    lovelace.resources.async_delete_item.assert_awaited_once_with("abc")


async def test_remove_entry_keeps_resource_when_other_entries_exist(
    hass: HomeAssistant,
) -> None:
    """When another entry remains, the Lovelace resource is left in place."""
    entry = _make_entry()
    entry.add_to_hass(hass)
    other = MockConfigEntry(
        domain=DOMAIN,
        data=BASE_ENTRY_DATA,
        options={},
        title="Other",
        unique_id="48.200_16.400",
    )
    other.add_to_hass(hass)

    existing = {
        "id": "abc",
        "url": f"{CARD_URL}?v={CARD_VERSION}",
        "res_type": "module",
    }
    lovelace = _build_lovelace([existing])
    hass.data["lovelace"] = lovelace

    await async_remove_entry(hass, entry)

    lovelace.resources.async_delete_item.assert_not_awaited()


async def test_remove_entry_noop_in_yaml_mode(hass: HomeAssistant) -> None:
    """YAML-mode Lovelace must not be mutated on removal."""
    entry = _make_entry()
    entry.add_to_hass(hass)

    existing = {
        "id": "abc",
        "url": f"{CARD_URL}?v={CARD_VERSION}",
        "res_type": "module",
    }
    lovelace = _build_lovelace([existing], mode="yaml")
    hass.data["lovelace"] = lovelace

    await async_remove_entry(hass, entry)

    lovelace.resources.async_delete_item.assert_not_awaited()


async def test_remove_entry_handles_missing_lovelace(hass: HomeAssistant) -> None:
    """No Lovelace data → return cleanly without raising."""
    entry = _make_entry()
    entry.add_to_hass(hass)
    hass.data.pop("lovelace", None)

    await async_remove_entry(hass, entry)  # must not raise


async def test_remove_entry_deletes_its_repair_issue(hass: HomeAssistant) -> None:
    """The removed entry's issue goes, even while other entries remain."""
    entry = _make_entry()
    entry.add_to_hass(hass)
    other = MockConfigEntry(
        domain=DOMAIN,
        data=BASE_ENTRY_DATA,
        options={},
        title="Other",
        unique_id="48.200_16.400",
    )
    other.add_to_hass(hass)
    for each in (entry, other):
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"tracker_missing_{each.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="tracker_missing",
            translation_placeholders={
                "entity_id": "device_tracker.car",
                "entry_title": each.title,
            },
        )

    await async_remove_entry(hass, entry)

    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, f"tracker_missing_{entry.entry_id}") is None
    assert registry.async_get_issue(DOMAIN, f"tracker_missing_{other.entry_id}")


async def test_setup_uses_no_deprecated_ha_api(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """HA reports deprecated API use to the logger, not via warnings.

    `frame.report_usage` logs through `_LOGGER.log` (at WARNING or ERROR)
    and never calls `warnings.warn`, so pytest.ini's
    `error::DeprecationWarning` cannot see it.

    Superseded as a *net* on 2026-08-29 by the `no_deprecated_ha_api`
    autouse fixture in conftest.py, which makes this assertion after every
    test and matches both of HA's message shapes — where this one sees only
    "Detected that custom integration ...", the lenient tier that misses any
    deprecated call made from a test file. Kept deliberately: it exercises a
    full entry setup, and a named test states the intent where an autouse
    fixture is easy to miss. The fixture is the real coverage; this is a
    readable anchor for it.
    """
    caplog.set_level(logging.WARNING)
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch(
        "custom_components.tankstellen_austria.coordinator.TankstellenCoordinator._fetch",
        new_callable=AsyncMock,
        return_value=[MOCK_STATION],
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert "Detected that custom integration" not in caplog.text


async def test_the_bundle_is_served_while_ha_is_starting(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """HA's web server answers before the started event, so the path must too.

    The resource of the last run already sends every dashboard to the bundle,
    and a page asks for it once: a 404 leaves the card out until a reload.
    """
    hass.set_state(CoreState.starting)
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, DOMAIN, {})
    client = await hass_client_no_auth()

    response = await client.get(CARD_URL)

    assert response.status == HTTPStatus.OK


async def test_an_entry_added_after_the_last_one_brings_the_card_back(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_fetch: AsyncMock,
    _disable_card_path_skip,
) -> None:
    """Without a restart: `async_setup` doesn't run a second time."""

    async def _add() -> MockConfigEntry:
        entry = _make_entry()
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    assert await async_setup_component(hass, "http", {})
    _stub_static(hass)
    resources = _stored_lovelace(hass, hass_storage)
    first = await _add()
    registered = [item["url"] for item in resources.async_items()]
    assert registered

    await hass.config_entries.async_remove(first.entry_id)
    await hass.async_block_till_done()
    assert resources.async_items() == []

    await _add()
    assert [item["url"] for item in resources.async_items()] == registered
