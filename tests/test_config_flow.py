"""Tests for the Tankstellen Austria config flow."""

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.tankstellen_austria.api import (
    EControlConnectionError,
    EControlHttpError,
    EControlTimeoutError,
)
from custom_components.tankstellen_austria.const import (
    CONF_DYNAMIC_ENTITY,
    CONF_FUEL_TYPES,
    CONF_INCLUDE_CLOSED,
    CONF_LATITUDE,
    CONF_LONG_TERM_STATISTICS,
    CONF_LONGITUDE,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    USER_AGENT,
)

from .conftest import make_response_cm

VALID_USER_INPUT = {
    "name": "Test Tankstelle",
    "location": {"latitude": 48.1478, "longitude": 16.5147},
    CONF_FUEL_TYPES: ["DIE", "SUP"],
    CONF_INCLUDE_CLOSED: True,
    CONF_SCAN_INTERVAL: 30,
}


async def test_form_shows(hass: HomeAssistant) -> None:
    """Test that the setup form is shown on init."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}


async def test_form_no_fuel_type(hass: HomeAssistant) -> None:
    """Test that selecting no fuel types triggers a validation error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**VALID_USER_INPUT, CONF_FUEL_TYPES: []},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get(CONF_FUEL_TYPES) == "no_fuel_type"


async def test_form_creates_entry(hass: HomeAssistant, mock_fetch) -> None:
    """Test that valid input creates a config entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        VALID_USER_INPUT,
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Tankstelle"
    assert result["data"][CONF_LATITUDE] == 48.1478
    assert result["data"][CONF_LONGITUDE] == 16.5147
    assert result["data"][CONF_FUEL_TYPES] == ["DIE", "SUP"]
    assert result["data"][CONF_INCLUDE_CLOSED] is True
    assert result["data"][CONF_SCAN_INTERVAL] == 30


async def test_form_accepts_zero_coordinates(hass: HomeAssistant, mock_fetch) -> None:
    """Test that 0,0 coordinates (Null Island) are accepted, not rejected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**VALID_USER_INPUT, "location": {"latitude": 0.0, "longitude": 0.0}},
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LATITUDE] == 0.0
    assert result["data"][CONF_LONGITUDE] == 0.0


async def test_duplicate_entry_aborted(hass: HomeAssistant, mock_fetch) -> None:
    """Test that a second entry for the same location is aborted."""
    for _ in range(2):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            VALID_USER_INPUT,
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow_shows(hass: HomeAssistant, mock_fetch) -> None:
    """Test that the options form is shown."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "init"


async def test_options_flow_updates(hass: HomeAssistant, mock_fetch) -> None:
    """Test that options flow saves updated settings."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "location": {"latitude": 48.1478, "longitude": 16.5147},
            CONF_FUEL_TYPES: ["DIE"],
            CONF_INCLUDE_CLOSED: False,
            CONF_SCAN_INTERVAL: 60,
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_FUEL_TYPES] == ["DIE"]
    assert entry.options[CONF_SCAN_INTERVAL] == 60
    assert entry.options[CONF_INCLUDE_CLOSED] is False
    # Drain the reload task spawned by the update listener so its
    # coordinator first-refresh completes before fixture teardown.
    await hass.async_block_till_done()


async def test_form_cannot_connect(hass: HomeAssistant) -> None:
    """Test that an API failure shows a cannot_connect error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(
        "custom_components.tankstellen_austria.config_flow._test_api_connection",
        new_callable=AsyncMock,
        return_value=False,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            VALID_USER_INPUT,
        )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get("base") == "cannot_connect"


async def test_options_flow_cannot_connect(hass: HomeAssistant, mock_fetch) -> None:
    """Options-flow submission with an API failure redisplays the form with cannot_connect.

    Parallel to test_form_cannot_connect (user flow) and
    test_reconfigure_cannot_connect (reconfigure flow) — the options flow
    took the same code path but had no regression guard.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    options = await hass.config_entries.options.async_init(entry.entry_id)
    with patch(
        "custom_components.tankstellen_austria.config_flow._test_api_connection",
        new_callable=AsyncMock,
        return_value=False,
    ):
        result = await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                "location": {"latitude": 48.1478, "longitude": 16.5147},
                CONF_FUEL_TYPES: ["DIE"],
                CONF_INCLUDE_CLOSED: True,
                CONF_SCAN_INTERVAL: 30,
            },
        )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get("base") == "cannot_connect"


async def test_connection_test_sends_canonical_user_agent(hass: HomeAssistant) -> None:
    """_test_api_connection sends the USER_AGENT constant (RFC-9110).

    Regression guard. Before v1.7.0 this call site sent
    'HomeAssistant tankstellen_austria/...' — missing the slash after
    HomeAssistant, making it RFC-9110-nonconformant. Parsers treat such a
    token as one opaque identifier, not a versioned product string. Any
    future inline-string regression here fails this test.
    """
    from custom_components.tankstellen_austria.config_flow import _test_api_connection

    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    session = MagicMock()
    session.get = MagicMock(return_value=make_response_cm(resp))

    with patch(
        "custom_components.tankstellen_austria.config_flow.async_get_clientsession",
        return_value=session,
    ):
        assert await _test_api_connection(hass, 48.0, 16.0, "DIE") is True

    assert session.get.called
    headers = session.get.call_args.kwargs["headers"]
    # No Accept-Encoding: passing one would replace aiohttp's own offer.
    assert headers == {"User-Agent": USER_AGENT}


async def test_options_flow_syncs_unique_id_on_location_change(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Changing location via the options flow rewrites the entry's unique_id.

    Otherwise the entry keeps the old coordinates' unique_id, and a later
    ``async_step_user`` at the new coordinates is not recognised as a
    duplicate. Reconfigure does the same
    (test_reconfigure_moves_the_location).
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    original_unique_id = entry.unique_id

    new_lat, new_lng = 47.0707, 15.4395  # Graz
    options = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        options["flow_id"],
        {
            "location": {"latitude": new_lat, "longitude": new_lng},
            CONF_FUEL_TYPES: ["DIE"],
            CONF_INCLUDE_CLOSED: True,
            CONF_SCAN_INTERVAL: 30,
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.unique_id != original_unique_id
    assert entry.unique_id == f"{round(new_lat, 3)}_{round(new_lng, 3)}"
    await hass.async_block_till_done()
    # The reload the save set off searches around the new point. It used to
    # start on the unique_id write, before the options were saved, and kept
    # asking for the old one.
    assert mock_fetch.call_args.args == ("DIE", new_lat, new_lng)


async def test_options_flow_blocks_collision_with_other_entry(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Options flow refuses a location change that would collide with another entry.

    Without the duplicate check the two entries would end up sharing the
    same identity in spirit (location) while keeping distinct entry_ids —
    a state HA's unique_id machinery isn't designed for.
    """
    # First entry at the Vienna coords.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)

    # Second entry at Graz coords.
    graz_lat, graz_lng = 47.0707, 15.4395
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **VALID_USER_INPUT,
            "name": "Graz",
            "location": {"latitude": graz_lat, "longitude": graz_lng},
        },
    )

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 2
    graz_entry = next(e for e in entries if e.title == "Graz")
    graz_original_unique_id = graz_entry.unique_id

    # Try to move the Graz entry onto the Vienna coords via options.
    options = await hass.config_entries.options.async_init(graz_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        options["flow_id"],
        {
            "location": VALID_USER_INPUT["location"],
            CONF_FUEL_TYPES: ["DIE"],
            CONF_INCLUDE_CLOSED: True,
            CONF_SCAN_INTERVAL: 30,
        },
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get("base") == "already_configured"
    # unique_id must not have been mutated on the collision path.
    assert graz_entry.unique_id == graz_original_unique_id


async def test_options_flow_no_fuel_type(hass: HomeAssistant, mock_fetch) -> None:
    """Test that clearing all fuel types in options flow shows an error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "location": {"latitude": 48.1478, "longitude": 16.5147},
            CONF_FUEL_TYPES: [],
            CONF_INCLUDE_CLOSED: True,
            CONF_SCAN_INTERVAL: 30,
        },
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get(CONF_FUEL_TYPES) == "no_fuel_type"


# ---------------------------------------------------------------------------
# Reconfigure flow
# ---------------------------------------------------------------------------


async def test_reconfigure_form_shows(hass: HomeAssistant, mock_fetch) -> None:
    """Reconfigure flow presents the form for an existing entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"


async def test_reconfigure_updates_entry_data_and_keeps_unique_id(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Reconfigure with a same-location change preserves unique_id and rewrites data."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    original_unique_id = entry.unique_id
    original_entry_id = entry.entry_id

    # Reconfigure with the same location but a different scan_interval + fuel types
    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "location": {"latitude": 48.1478, "longitude": 16.5147},
            CONF_FUEL_TYPES: ["DIE"],
            CONF_INCLUDE_CLOSED: False,
            CONF_SCAN_INTERVAL: 60,
        },
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"

    refreshed = hass.config_entries.async_get_entry(original_entry_id)
    assert refreshed is not None
    assert refreshed.unique_id == original_unique_id  # preserved
    assert refreshed.data[CONF_FUEL_TYPES] == ["DIE"]
    assert refreshed.data[CONF_SCAN_INTERVAL] == 60
    assert refreshed.data[CONF_INCLUDE_CLOSED] is False
    # Drain the single reload task, so its coordinator first-refresh
    # completes before fixture teardown.
    await hass.async_block_till_done()


async def test_reconfigure_after_options_save_wins(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Options and reconfigure write the same record to different stores.

    Readers merge options over data, so an options save used to outrank
    every later reconfigure silently. Reconfigure now clears options.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    settings = {key: value for key, value in VALID_USER_INPUT.items() if key != "name"}
    options = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        options["flow_id"], {**settings, CONF_SCAN_INTERVAL: 90}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_SCAN_INTERVAL] == 90

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {**settings, CONF_SCAN_INTERVAL: 120}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()

    refreshed = hass.config_entries.async_get_entry(entry.entry_id)
    assert refreshed is not None
    assert refreshed.options == {}
    assert {**refreshed.data, **refreshed.options}[CONF_SCAN_INTERVAL] == 120


@pytest.mark.parametrize("setup_failed", [False, True])
async def test_reconfigure_reloads_once(
    hass: HomeAssistant, mock_fetch, setup_failed: bool
) -> None:
    """New settings take effect at once, also when the setup had failed on the old.

    The update listener exists only after a successful setup. A flow that
    relies on it alone says "successful" while the entry stays dead.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    if setup_failed:
        with patch(
            "custom_components.tankstellen_austria.async_setup_entry",
            return_value=False,
        ):
            await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_ERROR

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    settings = {key: value for key, value in VALID_USER_INPUT.items() if key != "name"}
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {**settings, CONF_SCAN_INTERVAL: 60}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert reload.call_count == 1
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data[CONF_SCAN_INTERVAL] == 60


@pytest.mark.parametrize("move", [False, True])
@pytest.mark.parametrize(
    ("setup", "state"),
    [
        (None, ConfigEntryState.LOADED),
        ({"return_value": False}, ConfigEntryState.SETUP_ERROR),
        ({"side_effect": ConfigEntryNotReady}, ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_options_flow_reloads_once(
    hass: HomeAssistant,
    mock_fetch,
    setup: dict[str, Any] | None,
    state: ConfigEntryState,
    move: bool,
) -> None:
    """Saved options take effect at once, also when the setup had failed.

    With and without a new location, which changes the unique_id as well.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    if setup is not None:
        with patch("custom_components.tankstellen_austria.async_setup_entry", **setup):
            await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is state

    settings = {key: value for key, value in VALID_USER_INPUT.items() if key != "name"}
    if move:
        settings["location"] = {"latitude": 47.0707, "longitude": 15.4395}
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {**settings, CONF_SCAN_INTERVAL: 60}
        )
        await hass.async_block_till_done()
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert reload.call_count == 1
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.update_interval == timedelta(minutes=60)


async def test_reconfigure_cannot_connect(hass: HomeAssistant, mock_fetch) -> None:
    """API failure during reconfigure shows cannot_connect and does not mutate the entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    with patch(
        "custom_components.tankstellen_austria.config_flow._test_api_connection",
        new_callable=AsyncMock,
        return_value=False,
    ):
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"],
            {
                "location": {"latitude": 48.1478, "longitude": 16.5147},
                CONF_FUEL_TYPES: ["DIE"],
                CONF_INCLUDE_CLOSED: True,
                CONF_SCAN_INTERVAL: 30,
            },
        )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"].get("base") == "cannot_connect"


async def test_user_flow_defaults_statistics_off(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Submitting the form without the toggle stores the safe default.

    The field is `vol.Required` with `default=False`, so voluptuous fills it
    in — new entries must never silently opt into statistics.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], VALID_USER_INPUT
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LONG_TERM_STATISTICS] is False


async def test_options_flow_toggles_statistics(hass: HomeAssistant, mock_fetch) -> None:
    """The options flow can turn long-term statistics on."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "location": {"latitude": 48.1478, "longitude": 16.5147},
            CONF_FUEL_TYPES: ["DIE"],
            CONF_INCLUDE_CLOSED: False,
            CONF_SCAN_INTERVAL: 60,
            CONF_LONG_TERM_STATISTICS: True,
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_LONG_TERM_STATISTICS] is True
    # Drain the reload task spawned by the update listener so its
    # coordinator first-refresh completes before fixture teardown.
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("raised", "logged"),
    [
        (EControlTimeoutError("request timed out"), "timed out after 10s"),
        (
            EControlHttpError(503, "Service Unavailable"),
            "HTTP 503: Service Unavailable",
        ),
        (
            EControlConnectionError(aiohttp.ClientConnectionError("refused")),
            "ClientConnectionError: refused",
        ),
        (RuntimeError("boom"), "Unexpected error in API connection test"),
    ],
)
async def test_connection_test_logs_each_failure_and_returns_false(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    raised: Exception,
    logged: str,
) -> None:
    """Every probe failure turns into False plus a log line that says which one."""
    from custom_components.tankstellen_austria.config_flow import _test_api_connection

    with patch(
        "custom_components.tankstellen_austria.config_flow.check_connection",
        new_callable=AsyncMock,
        side_effect=raised,
    ):
        assert await _test_api_connection(hass, 48.0, 16.0, "DIE") is False
    assert logged in caplog.text


DYNAMIC_USER_INPUT = {**VALID_USER_INPUT, CONF_DYNAMIC_ENTITY: "device_tracker.phone"}
# What the frontend sends once the tracker field is cleared: no key at all.
FIXED_AGAIN_INPUT = {
    "location": {"latitude": 48.1478, "longitude": 16.5147},
    CONF_FUEL_TYPES: ["DIE", "SUP"],
    CONF_INCLUDE_CLOSED: True,
    CONF_SCAN_INTERVAL: 30,
}


async def test_options_flow_clears_dynamic_tracker(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Clearing the tracker in the options form puts the entry in fixed mode.

    The form validates the input against its schema, so a tracker offered as
    the field's `default` came straight back for the missing key.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"], DYNAMIC_USER_INPUT
    )
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.unique_id == "dynamic_device_tracker.phone"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], FIXED_AGAIN_INPUT
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DYNAMIC_ENTITY] is None
    assert entry.unique_id == "48.148_16.515"
    await hass.async_block_till_done()
    assert entry.runtime_data.dynamic_mode is False


async def test_reconfigure_clears_dynamic_tracker(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Clearing the tracker in the reconfigure form does the same."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"], DYNAMIC_USER_INPUT
    )
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], FIXED_AGAIN_INPUT
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_DYNAMIC_ENTITY] is None
    assert entry.unique_id == "48.148_16.515"
    await hass.async_block_till_done()


async def test_forms_suggest_the_current_tracker(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Both forms still open with the entry's tracker filled in."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"], DYNAMIC_USER_INPUT
    )
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    options = await hass.config_entries.options.async_init(entry.entry_id)
    reconfigure = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    for form in (options, reconfigure):
        key = next(k for k in form["data_schema"].schema if k == CONF_DYNAMIC_ENTITY)
        assert key.description == {"suggested_value": "device_tracker.phone"}


async def test_reconfigure_moves_the_location(hass: HomeAssistant, mock_fetch) -> None:
    """A new location goes through reconfigure, and the unique_id follows it."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(result["flow_id"], VALID_USER_INPUT)
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    new_lat, new_lng = 47.0707, 15.4395  # Graz
    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {**FIXED_AGAIN_INPUT, "location": {"latitude": new_lat, "longitude": new_lng}},
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == f"{round(new_lat, 3)}_{round(new_lng, 3)}"
    assert entry.data[CONF_LATITUDE] == new_lat
    await hass.async_block_till_done()
    assert mock_fetch.call_args.args[1:] == (new_lat, new_lng)


async def test_reconfigure_blocks_collision_with_other_entry(
    hass: HomeAssistant, mock_fetch
) -> None:
    """Reconfigure onto another entry's location aborts and changes nothing."""
    for user_input in (
        VALID_USER_INPUT,
        {**VALID_USER_INPUT, "location": {"latitude": 47.0707, "longitude": 15.4395}},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        await hass.config_entries.flow.async_configure(result["flow_id"], user_input)
    vienna, graz = hass.config_entries.async_entries(DOMAIN)

    flow = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": graz.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], FIXED_AGAIN_INPUT
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert graz.unique_id == "47.071_15.44"
    assert graz.data[CONF_LATITUDE] == 47.0707
    assert vienna.unique_id == "48.148_16.515"
