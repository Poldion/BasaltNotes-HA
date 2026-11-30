"""Button: write the weekly report now instead of waiting for Sunday night."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BasaltConfigEntry, async_report
from .const import CONF_VAULT_NAME, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BasaltConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button, only when a report model is chosen and the log is on."""
    if entry.runtime_data.log is not None and entry.runtime_data.review_entity:
        async_add_entities([BasaltReportButton(entry)])


class BasaltReportButton(ButtonEntity):
    """Writes the weekly report into the vault."""

    _attr_has_entity_name = True
    _attr_translation_key = "report"

    def __init__(self, entry: BasaltConfigEntry) -> None:
        """Initialize the button."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_report"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data[CONF_VAULT_NAME],
            manufacturer="BasaltNotes",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_URL],
        )

    async def async_press(self) -> None:
        """Write the report in the background; it can take a few minutes."""
        self._entry.async_create_background_task(
            self.hass, async_report(self.hass, self._entry), "basaltnotes_report_button"
        )
