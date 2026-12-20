"""Repairs platform for Bermuda BLE Trilateration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import AreaSelector

from .const import CONF_EXCLUDED_SCANNERS, DOMAIN, REPAIR_SCANNER_WITHOUT_AREA
from .util import mac_math_offset, mac_norm

if TYPE_CHECKING:
    from homeassistant import data_entry_flow
    from homeassistant.core import HomeAssistant

CONF_AREA = "area"


class ScannerWithoutAreaRepairFlow(RepairsFlow):
    """
    Offer the ways out of a "scanner has no area" repair.

    The flow opens on a menu, so that each choice is labelled with what it
    does: give the scanner an area, exclude the scanner from Bermuda, or
    ignore the repair.
    """

    def __init__(self, address: str) -> None:
        """Initialise with the address of the scanner this repair is about."""
        self._address = mac_norm(address)

    def _placeholders(self) -> dict[str, str] | None:
        """The issue's own placeholders (naming the scanner), for our step texts."""
        if issue := ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id):
            return issue.translation_placeholders
        return None

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Show the available actions."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["assign_area", "exclude", "ignore"],
            description_placeholders=self._placeholders(),
        )

    async def async_step_assign_area(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Ask for an area, and assign it to the scanner's device(s)."""
        if user_input is not None:
            devreg = dr.async_get(self.hass)
            devices = self._scanner_registry_devices(devreg)
            if not devices:
                return self.async_abort(reason="device_not_found", description_placeholders=self._placeholders())
            for device in devices:
                # A proxy is commonly several devices in the registry (the
                # bluetooth integration's, ESPHome's or Shelly's, and our own).
                # They are one physical thing, so fill in all that lack an area
                # but leave alone any the user has already placed.
                if device.area_id is None:
                    devreg.async_update_device(device.id, area_id=user_input[CONF_AREA])
            # The coordinator picks the change up from the device registry.
            return self.async_create_entry(data={})

        return self.async_show_form(
            step_id="assign_area",
            data_schema=vol.Schema({vol.Required(CONF_AREA): AreaSelector()}),
            description_placeholders=self._placeholders(),
        )

    async def async_step_exclude(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Add the scanner to the excluded scanners."""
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

    async def async_step_ignore(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """
        Ignore the repair, as the "Ignore" button on a non-fixable repair does.

        Home Assistant only offers that button on repairs without a fix flow,
        so we provide the same thing here. Ending on an abort keeps the (now
        ignored) repair, where finishing the flow would delete it.
        """
        # The repair may have been cleared while the menu was open (the scanner
        # was given an area, say), and ignoring a missing issue raises.
        if ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id) is not None:
            ir.async_ignore_issue(self.hass, self.handler, self.issue_id, True)
        return self.async_abort(reason="ignored", description_placeholders=self._placeholders())

    def _scanner_registry_devices(self, devreg: dr.DeviceRegistry) -> list[dr.DeviceEntry]:
        """
        Return the device registry entries that are this scanner.

        A proxy's wifi, ethernet and bluetooth MACs sit within a few addresses
        of each other, and we can't tell which one the scanner reports. This
        searches the same range of addresses, in the same way, as
        BermudaDevice.async_as_scanner_resolve_device_entries, so that we
        find every device it may take the scanner's area from.
        """
        connections = set()
        for offset in range(-3, 3):
            if (altmac := mac_math_offset(self._address, offset)) is not None:
                connections.add((dr.CONNECTION_BLUETOOTH, altmac.upper()))
                connections.add((dr.CONNECTION_NETWORK_MAC, altmac))
        # See async_as_scanner_resolve_device_entries for why both calls.
        if hasattr(devreg, "async_get_devices"):
            return list(devreg.async_get_devices(connections=connections))
        return list(devreg.devices.get_entries(None, connections=connections))


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the flow that fixes the given issue."""
    if issue_id.startswith(REPAIR_SCANNER_WITHOUT_AREA) and data and isinstance(address := data.get("address"), str):
        return ScannerWithoutAreaRepairFlow(address)
    return ConfirmRepairFlow()
