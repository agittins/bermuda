"""Repairs platform for Bermuda BLE Trilateration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.helpers import issue_registry as ir

from .const import CONF_EXCLUDED_SCANNERS, DOMAIN, REPAIR_SCANNER_WITHOUT_AREA
from .util import mac_norm

if TYPE_CHECKING:
    from homeassistant import data_entry_flow
    from homeassistant.core import HomeAssistant


class ExcludeScannerRepairFlow(RepairsFlow):
    """
    Fix a "scanner has no area" repair by excluding that scanner from Bermuda.

    Assigning the scanner an area clears the repair on its own, so the only
    thing left for a fix flow to do is the other way out: tell Bermuda to
    ignore the scanner altogether.
    """

    def __init__(self, address: str) -> None:
        """Initialise with the address of the scanner this repair is about."""
        self._address = mac_norm(address)

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Handle the first step of the fix flow."""
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Ask for confirmation, then add the scanner to the excluded scanners."""
        if user_input is not None:
            for entry in self.hass.config_entries.async_entries(DOMAIN):
                excluded = {mac_norm(address) for address in entry.options.get(CONF_EXCLUDED_SCANNERS, [])}
                if self._address not in excluded:
                    # Updating the options reloads the entry, and the new
                    # coordinator will no longer treat this as a scanner.
                    self.hass.config_entries.async_update_entry(
                        entry,
                        options={**entry.options, CONF_EXCLUDED_SCANNERS: sorted(excluded | {self._address})},
                    )
            return self.async_create_entry(data={})

        description_placeholders = None
        if issue := ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id):
            description_placeholders = issue.translation_placeholders

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders=description_placeholders,
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the flow that fixes the given issue."""
    if issue_id.startswith(REPAIR_SCANNER_WITHOUT_AREA) and data and isinstance(address := data.get("address"), str):
        return ExcludeScannerRepairFlow(address)
    return ConfirmRepairFlow()
