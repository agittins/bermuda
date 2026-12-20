"""Repairs platform for Bermuda BLE Trilateration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import AreaSelector

from .const import CONF_EXCLUDED_SCANNERS, DOMAIN, REPAIR_SCANNER_WITHOUT_AREA
from .util import mac_norm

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

    def _placeholders(self) -> dict[str, str]:
        """The issue's own placeholders (naming the scanner), for our step texts."""
        issue = ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id)
        if issue is not None and issue.translation_placeholders:
            return issue.translation_placeholders
        # The repair can be cleared while its dialog is open. Our texts still
        # need the placeholder, so name the scanner by its address.
        return {"scanner": self._address}

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Show the available actions."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["assign_area", "exclude", "ignore"],
            description_placeholders=self._placeholders(),
        )

    async def async_step_assign_area(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        """Ask for an area, and assign it to the scanner's device(s)."""
        errors: dict[str, str] = {}
        if user_input is not None and ar.async_get(self.hass).async_get_area(user_input[CONF_AREA]) is None:
            # Deleted since the form was shown, say. Newer versions of Home
            # Assistant refuse to put a device in an area that doesn't exist, and
            # older ones would store the dangling id, so ask again instead.
            errors["base"] = "area_not_found"
        elif user_input is not None:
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
            errors=errors,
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
        if ir.async_get(self.hass).async_get_issue(self.handler, self.issue_id) is None:
            # The repair was cleared while the menu was open (the scanner was
            # given an area, say). There is nothing left to ignore, and trying
            # to ignore a missing issue raises.
            return self.async_abort(reason="already_resolved", description_placeholders=self._placeholders())
        ir.async_ignore_issue(self.hass, self.handler, self.issue_id, True)
        return self.async_abort(reason="ignored", description_placeholders=self._placeholders())

    def _scanner_registry_devices(self, devreg: dr.DeviceRegistry) -> list[dr.DeviceEntry]:
        """
        Return the device registry entries that are this scanner.

        These are the devices registered under the scanner's own address, or
        under the bluetooth and wifi addresses that Bermuda has resolved for it.

        This is deliberately narrower than the search that found those
        addresses (BermudaDevice.async_as_scanner_resolve_device_entries looks
        over a range of neighbouring addresses, as a proxy's wifi, ethernet and
        bluetooth MACs sit close together). That range can also take in an
        unrelated device - the next board from the same batch, say - which is
        tolerable when reading, but we are about to write an area to these.
        """
        address_ble = address_wifi = None
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            coordinator = getattr(getattr(entry, "runtime_data", None), "coordinator", None)
            if coordinator is not None and (scanner := coordinator.devices.get(self._address)) is not None:
                address_ble = scanner.address_ble_mac
                address_wifi = scanner.address_wifi_mac
        connections = set()
        for address in (self._address, address_ble, address_wifi):
            if address:
                connections.add((dr.CONNECTION_BLUETOOTH, str(address).upper()))
                connections.add((dr.CONNECTION_NETWORK_MAC, str(address).lower()))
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
