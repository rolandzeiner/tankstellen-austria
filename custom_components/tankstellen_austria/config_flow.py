"""Config flow for Tankstellen Austria."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    LocationSelector,
    LocationSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import (
    PROBE_TIMEOUT_SECONDS,
    SEARCH_URL,
    EControlConnectionError,
    EControlHttpError,
    EControlTimeoutError,
    check_connection,
)
from .const import (
    CONF_DYNAMIC_ENTITY,
    CONF_FUEL_TYPES,
    CONF_INCLUDE_CLOSED,
    CONF_LATITUDE,
    CONF_LONG_TERM_STATISTICS,
    CONF_LONGITUDE,
    CONF_SCAN_INTERVAL,
    DEFAULT_INCLUDE_CLOSED,
    DEFAULT_LONG_TERM_STATISTICS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FUEL_TYPES,
    MAX_POLL_MINUTES,
    MIN_POLL_MINUTES,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)


async def _test_api_connection(
    hass: HomeAssistant, lat: float, lng: float, fuel_type: str
) -> bool:
    """Return True if the E-Control API is reachable with the given coordinates."""
    try:
        await check_connection(
            async_get_clientsession(hass),
            latitude=lat,
            longitude=lng,
            fuel_type=fuel_type,
            user_agent=USER_AGENT,
        )
    except EControlTimeoutError:
        _LOGGER.warning(
            "API connection test timed out after %ds (%s)",
            PROBE_TIMEOUT_SECONDS,
            SEARCH_URL,
        )
        return False
    except EControlHttpError as err:
        _LOGGER.warning(
            "API connection test failed with HTTP %s: %s (%s)",
            err.status,
            err.reason,
            SEARCH_URL,
        )
        return False
    except EControlConnectionError as err:
        _LOGGER.warning(
            "API connection test failed: %s: %s (%s)",
            err.error_type,
            err.error,
            SEARCH_URL,
        )
        return False
    except Exception:
        _LOGGER.exception("Unexpected error in API connection test (%s)", SEARCH_URL)
        return False
    return True


def _build_schema(
    defaults: dict[str, Any],
    include_name: bool = False,
    include_dynamic: bool = False,
) -> vol.Schema:
    """Build the shared config/options form schema."""
    fields: dict[Any, Any] = {}
    if include_name:
        fields[vol.Required("name", default=defaults.get("name", "Tankstellen"))] = (
            TextSelector()
        )
    fields[
        vol.Required(
            "location",
            default={
                "latitude": defaults[CONF_LATITUDE],
                "longitude": defaults[CONF_LONGITUDE],
            },
        )
    ] = LocationSelector(LocationSelectorConfig())
    fuel_options: list[SelectOptionDict] = [
        SelectOptionDict(value=k, label=v) for k, v in FUEL_TYPES.items()
    ]
    fields[
        vol.Required(
            CONF_FUEL_TYPES, default=defaults.get(CONF_FUEL_TYPES, ["DIE", "SUP"])
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=fuel_options,
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )
    fields[
        vol.Required(
            CONF_INCLUDE_CLOSED,
            default=defaults.get(CONF_INCLUDE_CLOSED, DEFAULT_INCLUDE_CLOSED),
        )
    ] = BooleanSelector()
    fields[
        vol.Required(
            CONF_SCAN_INTERVAL,
            default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
    ] = NumberSelector(
        NumberSelectorConfig(
            min=MIN_POLL_MINUTES,
            max=MAX_POLL_MINUTES,
            step=5,
            unit_of_measurement="min",
            mode=NumberSelectorMode.BOX,
        )
    )
    fields[
        vol.Required(
            CONF_LONG_TERM_STATISTICS,
            default=defaults.get(
                CONF_LONG_TERM_STATISTICS, DEFAULT_LONG_TERM_STATISTICS
            ),
        )
    ] = BooleanSelector()
    if include_dynamic:
        # The current tracker is a suggestion, never a `default`: a cleared
        # field arrives as a missing key, the flow validates the input
        # against this schema, and a default would put the tracker straight
        # back, so the entry could never return to a fixed location.
        existing = defaults.get(CONF_DYNAMIC_ENTITY) or None
        key = (
            vol.Optional(CONF_DYNAMIC_ENTITY, description={"suggested_value": existing})
            if existing
            else vol.Optional(CONF_DYNAMIC_ENTITY)
        )
        # Filters belong under `filter`; the flat `domain=` kwarg is the
        # legacy shape core keeps only for backwards compatibility. A dict
        # literal rather than EntityFilterSelectorConfig(...) on purpose: core
        # retypes this field to EntityWithDeviceFilterSelectorConfig in 2026.8,
        # and a parent TypedDict is not assignable to the child under
        # mypy --strict. The literal satisfies both.
        fields[key] = EntitySelector(
            EntitySelectorConfig(filter={"domain": "device_tracker"})
        )
    return vol.Schema(fields)


def _validate_user_input(
    user_input: dict[str, Any],
) -> tuple[float | None, float | None, list[str], dict[str, str]]:
    """Extract + validate location + fuel types from form input.

    Returns (lat, lng, fuel_types, errors). If errors is non-empty the caller
    should show the form again.
    """
    errors: dict[str, str] = {}
    location = user_input.get("location", {})
    lat = location.get("latitude")
    lng = location.get("longitude")
    fuel_types: list[str] = user_input.get(CONF_FUEL_TYPES, [])

    if lat is None or lng is None:
        errors["location"] = "invalid_location"
    elif not fuel_types:
        errors[CONF_FUEL_TYPES] = "no_fuel_type"
    return lat, lng, fuel_types, errors


def _build_entry_data(
    user_input: dict[str, Any],
    lat: float,
    lng: float,
    fuel_types: list[str],
) -> dict[str, Any]:
    """Pack validated input into the ConfigEntry data dict shape."""
    return {
        CONF_LATITUDE: lat,
        CONF_LONGITUDE: lng,
        CONF_FUEL_TYPES: fuel_types,
        CONF_INCLUDE_CLOSED: user_input.get(
            CONF_INCLUDE_CLOSED, DEFAULT_INCLUDE_CLOSED
        ),
        CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        CONF_LONG_TERM_STATISTICS: user_input.get(
            CONF_LONG_TERM_STATISTICS, DEFAULT_LONG_TERM_STATISTICS
        ),
        CONF_DYNAMIC_ENTITY: user_input.get(CONF_DYNAMIC_ENTITY) or None,
    }


def _compute_unique_id(dynamic_entity: str | None, lat: float, lng: float) -> str:
    """Stable formula since v1.2.1 — must not change or existing entries break."""
    if dynamic_entity:
        return f"dynamic_{dynamic_entity}"
    return f"{round(lat, 3)}_{round(lng, 3)}"


class TankstellenConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Tankstellen Austria."""

    # Bump VERSION + add async_migrate_entry when entry.data shape changes
    # in a non-additive way (renames, removals, type changes). MINOR_VERSION
    # bumps for additive changes that older HA versions can still load.
    # Tracks the config-entry schema, NOT the integration release version.
    VERSION = 1
    MINOR_VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> TankstellenOptionsFlow:
        """Return the options flow handler."""
        return TankstellenOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            lat, lng, fuel_types, errors = _validate_user_input(user_input)
            if not errors:
                assert lat is not None and lng is not None
                if not await _test_api_connection(self.hass, lat, lng, fuel_types[0]):
                    errors["base"] = "cannot_connect"
                else:
                    dynamic_entity = user_input.get(CONF_DYNAMIC_ENTITY) or None
                    await self.async_set_unique_id(
                        _compute_unique_id(dynamic_entity, lat, lng)
                    )
                    self._abort_if_unique_id_configured(reload_on_update=False)

                    title = user_input.get("name", "Tankstellen")
                    return self.async_create_entry(
                        title=title,
                        data=_build_entry_data(user_input, lat, lng, fuel_types),
                    )

        defaults: dict[str, Any] = {
            "name": "Tankstellen",
            CONF_LATITUDE: self.hass.config.latitude,
            CONF_LONGITUDE: self.hass.config.longitude,
        }
        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema(
                defaults, include_name=True, include_dynamic=True
            ),
            errors=errors,
        )

    def _save_and_abort(self, entry: ConfigEntry, **changes: Any) -> ConfigFlowResult:
        """Write the entry and end the flow; a changed entry reloads once.

        The update listener from __init__.py reloads on this write; a
        reloading abort next to it would reload twice. It exists only after a
        successful setup, so for an entry whose setup failed the flow reloads
        here. Otherwise it would say "successful" while the entry stays as it
        was: until its next retry, or for good after a setup error.
        """
        if entry.update_listeners:
            return self.async_update_and_abort(entry, **changes)
        return self.async_update_reload_and_abort(entry, **changes)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of an existing entry.

        Lets the user change location/fuel types/dynamic tracker without
        deleting the entry. Entity unique_ids stay the same; the entry's data
        and unique_id are rewritten and its options cleared.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            lat, lng, fuel_types, errors = _validate_user_input(user_input)
            if not errors:
                assert lat is not None and lng is not None
                if not await _test_api_connection(self.hass, lat, lng, fuel_types[0]):
                    errors["base"] = "cannot_connect"
                else:
                    dynamic_entity = user_input.get(CONF_DYNAMIC_ENTITY) or None
                    # A moved location or another tracker changes the
                    # unique_id, and the entry takes the new one with it, as
                    # in the options flow. Only a unique_id that belongs to a
                    # *different* entry aborts. (`_abort_if_unique_id_mismatch`
                    # is for integrations whose unique_id names an account:
                    # here it refused every move of more than about 100 m.)
                    new_unique_id = _compute_unique_id(dynamic_entity, lat, lng)
                    for other in self._async_current_entries(include_ignore=False):
                        if (
                            other.entry_id != entry.entry_id
                            and other.unique_id == new_unique_id
                        ):
                            return self.async_abort(reason="already_configured")
                    # options={}: the form showed every setting merged, so
                    # what was submitted is the whole truth. The options
                    # flow writes the same record to entry.options, and
                    # every reader merges options over data, so a copy left
                    # there would outrank this write.
                    return self._save_and_abort(
                        entry,
                        unique_id=new_unique_id,
                        data=_build_entry_data(user_input, lat, lng, fuel_types),
                        options={},
                    )

        current = {**entry.data, **entry.options}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_build_schema(current, include_dynamic=True),
            errors=errors,
        )


class TankstellenOptionsFlow(OptionsFlow):
    """Handle options for Tankstellen Austria."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle options."""
        errors: dict[str, str] = {}
        config = {**self.config_entry.data, **self.config_entry.options}

        if user_input is not None:
            lat, lng, fuel_types, errors = _validate_user_input(user_input)
            if not errors:
                assert lat is not None and lng is not None
                if not await _test_api_connection(self.hass, lat, lng, fuel_types[0]):
                    errors["base"] = "cannot_connect"
                else:
                    # Location and tracker both feed into `unique_id`, so it
                    # is rewritten here as in reconfigure; otherwise a later
                    # "Add Entry" at the new coordinates would not be
                    # recognised as a duplicate.
                    dynamic_entity = user_input.get(CONF_DYNAMIC_ENTITY) or None
                    new_unique_id = _compute_unique_id(dynamic_entity, lat, lng)
                    options = _build_entry_data(user_input, lat, lng, fuel_types)
                    if new_unique_id != self.config_entry.unique_id and any(
                        other.entry_id != self.config_entry.entry_id
                        and other.unique_id == new_unique_id
                        for other in self.hass.config_entries.async_entries(DOMAIN)
                    ):
                        errors["base"] = "already_configured"
                    else:
                        # The options go in with the unique_id, in one write.
                        # Any write runs the update listener, and its reload
                        # starts at once: after a write of the unique_id alone
                        # it would build the coordinator from the old options,
                        # and the options saved a moment later would find no
                        # listener, since the unload removes it. Look for the
                        # listener before the write for the same reason. There
                        # is none after a failed setup, and then the reload
                        # starts here, as in _save_and_abort.
                        has_listener = bool(self.config_entry.update_listeners)
                        self.hass.config_entries.async_update_entry(
                            self.config_entry,
                            unique_id=new_unique_id,
                            options=options,
                        )
                        if not has_listener:
                            self.hass.config_entries.async_schedule_reload(
                                self.config_entry.entry_id
                            )
                        return self.async_create_entry(data=options)

        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(config, include_dynamic=True),
            errors=errors,
        )
