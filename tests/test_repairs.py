"""Tests for Bermuda's repairs: one fixable repair per scanner that lacks an area."""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bermuda.const import CONF_EXCLUDED_SCANNERS
from custom_components.bermuda.const import CONF_MAX_RADIUS
from custom_components.bermuda.const import DOMAIN
from custom_components.bermuda.const import REPAIR_SCANNER_WITHOUT_AREA
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator
from custom_components.bermuda.repairs import ScannerWithoutAreaRepairFlow
from custom_components.bermuda.repairs import async_create_fix_flow

KITCHEN = "aa:bb:cc:dd:ee:05"
ATTIC = "aa:bb:cc:dd:ee:06"
WIFI_OF_KITCHEN = "aa:bb:cc:dd:ee:03"  # an ESP's wifi MAC is its bluetooth MAC - 2
WIFI_OF_ATTIC = "aa:bb:cc:dd:ee:04"
FAR_AWAY = "aa:bb:cc:dd:ee:40"  # outside the range of addresses a scanner is matched on


def _issue_id(address: str) -> str:
    return f"{REPAIR_SCANNER_WITHOUT_AREA}_{address}"


def _bermuda_issue_ids(hass: HomeAssistant) -> set[str]:
    return {issue_id for domain, issue_id in ir.async_get(hass).issues if domain == DOMAIN}


def _manage(coordinator: SimpleNamespace, scanners: dict[str, str]) -> None:
    BermudaDataUpdateCoordinator._async_manage_repair_scanners_without_areas(coordinator, scanners)


async def test_each_scanner_without_area_gets_its_own_fixable_repair(hass: HomeAssistant):
    """Repairs are raised per scanner, carry the scanner's address, and clear individually."""
    coordinator = SimpleNamespace(hass=hass, _scanners_without_areas=None)

    _manage(coordinator, {KITCHEN: "Kitchen repeater", ATTIC: "Attic proxy"})

    assert _bermuda_issue_ids(hass) == {_issue_id(KITCHEN), _issue_id(ATTIC)}
    issue = ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(KITCHEN))
    assert issue.is_fixable is True
    assert issue.translation_key == REPAIR_SCANNER_WITHOUT_AREA
    assert issue.translation_placeholders == {"scanner": "Kitchen repeater"}
    assert issue.data == {"address": KITCHEN}

    # The attic proxy is given an area: only its repair goes away.
    _manage(coordinator, {KITCHEN: "Kitchen repeater"})
    assert _bermuda_issue_ids(hass) == {_issue_id(KITCHEN)}

    _manage(coordinator, {})
    assert _bermuda_issue_ids(hass) == set()


async def test_ignored_repair_stays_ignored_while_other_scanners_change(hass: HomeAssistant):
    """A repair that is still valid is not re-created, so the user's "ignore" sticks."""
    coordinator = SimpleNamespace(hass=hass, _scanners_without_areas=None)
    _manage(coordinator, {KITCHEN: "Kitchen repeater"})
    ir.async_get(hass).async_ignore(DOMAIN, _issue_id(KITCHEN), True)

    _manage(coordinator, {KITCHEN: "Kitchen repeater", ATTIC: "Attic proxy"})
    _manage(coordinator, {KITCHEN: "Kitchen repeater"})

    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(KITCHEN)).dismissed_version is not None


async def test_new_coordinator_sweeps_repairs_left_by_the_previous_one(hass: HomeAssistant):
    """
    After a reload, repairs that no longer apply are cleared.

    This is how an exclusion (which reloads the entry) gets rid of its repair,
    and it also removes the single combined repair used by earlier versions.
    """
    for issue_id in (REPAIR_SCANNER_WITHOUT_AREA, _issue_id(KITCHEN), _issue_id(ATTIC)):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            translation_key=REPAIR_SCANNER_WITHOUT_AREA,
            severity=ir.IssueSeverity.ERROR,
            is_fixable=True,
        )

    coordinator = SimpleNamespace(hass=hass, _scanners_without_areas=None)
    _manage(coordinator, {ATTIC: "Attic proxy"})

    assert _bermuda_issue_ids(hass) == {_issue_id(ATTIC)}


async def test_deleted_repair_is_raised_again_if_still_without_area(hass: HomeAssistant):
    """A finished fix flow deletes its repair; if the scanner still has no area, it returns."""
    coordinator = SimpleNamespace(hass=hass, _scanners_without_areas=None)
    _manage(coordinator, {KITCHEN: "Kitchen repeater"})
    ir.async_delete_issue(hass, DOMAIN, _issue_id(KITCHEN))

    _manage(coordinator, {KITCHEN: "Kitchen repeater"})

    assert _bermuda_issue_ids(hass) == {_issue_id(KITCHEN)}


async def test_fix_flow_is_chosen_by_issue(hass: HomeAssistant):
    """Area repairs get the menu flow; anything else just gets a confirmation."""
    flow = await async_create_fix_flow(hass, _issue_id(KITCHEN), {"address": KITCHEN})
    assert isinstance(flow, ScannerWithoutAreaRepairFlow)

    assert isinstance(await async_create_fix_flow(hass, "something_else", None), ConfirmRepairFlow)
    assert isinstance(await async_create_fix_flow(hass, _issue_id(KITCHEN), None), ConfirmRepairFlow)


async def _start_flow(hass: HomeAssistant, address: str = KITCHEN) -> ScannerWithoutAreaRepairFlow:
    """Raise the repair for a scanner and return its fix flow, ready to step through."""
    assert await async_setup_component(hass, "repairs", {})
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(KITCHEN),
        translation_key=REPAIR_SCANNER_WITHOUT_AREA,
        translation_placeholders={"scanner": "Kitchen repeater"},
        data={"address": KITCHEN},
        severity=ir.IssueSeverity.ERROR,
        is_fixable=True,
    )
    flow = await async_create_fix_flow(hass, _issue_id(KITCHEN), {"address": address})
    flow.hass = hass
    flow.handler = DOMAIN
    flow.issue_id = _issue_id(KITCHEN)
    return flow


async def test_fix_flow_opens_on_a_menu_of_actions(hass: HomeAssistant):
    """The first step names each action, rather than offering a bare "submit"."""
    flow = await _start_flow(hass)

    result = await flow.async_step_init()

    assert result["type"] == FlowResultType.MENU
    assert result["step_id"] == "init"
    assert result["menu_options"] == ["assign_area", "exclude", "ignore"]
    assert result["description_placeholders"] == {"scanner": "Kitchen repeater"}


async def test_fix_flow_excludes_the_scanner(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """The exclude action adds that scanner to the excluded scanners, keeping other options."""
    hass.config_entries.async_update_entry(
        setup_bermuda_entry, options={CONF_MAX_RADIUS: 12.0, CONF_EXCLUDED_SCANNERS: [ATTIC]}
    )
    await hass.async_block_till_done()
    flow = await _start_flow(hass, KITCHEN.upper())

    # Merely opening the menu changes nothing.
    await flow.async_step_init()
    assert setup_bermuda_entry.options[CONF_EXCLUDED_SCANNERS] == [ATTIC]

    result = await flow.async_step_exclude()
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {CONF_MAX_RADIUS: 12.0, CONF_EXCLUDED_SCANNERS: [KITCHEN, ATTIC]}

    # The options change reloads the entry, and the new coordinator honours it.
    await hass.async_block_till_done()
    assert setup_bermuda_entry.runtime_data.coordinator._excluded_scanners == frozenset({KITCHEN, ATTIC})


async def test_fix_flow_assigns_an_area(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """The area action fills in the area on the scanner's devices that lack one."""
    devreg = dr.async_get(hass)
    # Newer versions of Home Assistant refuse to put a device in an area that doesn't exist.
    area_reg = ar.async_get(hass)
    kitchen = area_reg.async_create("Kitchen").id
    garage = area_reg.async_create("Garage").id
    other_entry = MockConfigEntry(domain="other")
    other_entry.add_to_hass(hass)
    # Bermuda has resolved the proxy's wifi mac (as it does from the ESPHome / Shelly device).
    coordinator = setup_bermuda_entry.runtime_data.coordinator
    scanner = coordinator._get_or_create_device(KITCHEN)
    scanner.address_ble_mac = KITCHEN
    scanner.address_wifi_mac = WIFI_OF_KITCHEN
    # The bluetooth integration's device for the proxy, which has no area...
    bt_device = devreg.async_get_or_create(
        config_entry_id=other_entry.entry_id, connections={(dr.CONNECTION_BLUETOOTH, KITCHEN.upper())}
    )
    # ...its ESPHome / Shelly device, known by that wifi mac, which has none either...
    wifi_device = devreg.async_get_or_create(
        config_entry_id=other_entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, WIFI_OF_KITCHEN)}
    )
    # ...and one more device for the same proxy, which the user has already placed elsewhere.
    # (Under its own connection, so that it is a separate device on any version of Home Assistant.)
    placed_device = devreg.async_get_or_create(
        config_entry_id=setup_bermuda_entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, KITCHEN)},
    )
    devreg.async_update_device(placed_device.id, area_id=garage)
    flow = await _start_flow(hass)

    result = await flow.async_step_assign_area()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "assign_area"
    assert devreg.async_get(bt_device.id).area_id is None

    result = await flow.async_step_assign_area({"area": kitchen})

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert devreg.async_get(bt_device.id).area_id == kitchen
    assert devreg.async_get(wifi_device.id).area_id == kitchen
    assert devreg.async_get(placed_device.id).area_id == garage


async def test_fix_flow_assign_area_leaves_neighbouring_addresses_alone(
    hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry
):
    """Devices on addresses next to the scanner's must not be given the area.

    A proxy's own MACs sit a few addresses apart, and so do those of the next
    board from the same batch. Bermuda searches that whole range to work out
    which devices a scanner is, but an area is only written to the devices
    on the addresses it settled on.
    """
    devreg = dr.async_get(hass)
    kitchen = ar.async_get(hass).async_create("Kitchen").id
    other_entry = MockConfigEntry(domain="other")
    other_entry.add_to_hass(hass)
    ours = devreg.async_get_or_create(
        config_entry_id=other_entry.entry_id, connections={(dr.CONNECTION_BLUETOOTH, KITCHEN.upper())}
    )
    neighbours = [
        devreg.async_get_or_create(config_entry_id=other_entry.entry_id, connections={connection})
        for connection in (
            (dr.CONNECTION_BLUETOOTH, ATTIC.upper()),  # another proxy, one address up
            (dr.CONNECTION_NETWORK_MAC, WIFI_OF_ATTIC),  # ...and its wifi mac, one address down
            (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:07"),  # some other board, two addresses up
            (dr.CONNECTION_NETWORK_MAC, WIFI_OF_KITCHEN),  # two down, but Bermuda hasn't resolved it as ours
        )
    ]
    flow = await _start_flow(hass)

    result = await flow.async_step_assign_area({"area": kitchen})

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert devreg.async_get(ours.id).area_id == kitchen
    assert [devreg.async_get(device.id).area_id for device in neighbours] == [None, None, None, None]


async def test_fix_flow_assign_area_rejects_an_area_that_is_gone(hass: HomeAssistant):
    """An area that doesn't exist (any more) is asked for again, not passed to the registry."""
    devreg = dr.async_get(hass)
    other_entry = MockConfigEntry(domain="other")
    other_entry.add_to_hass(hass)
    device = devreg.async_get_or_create(
        config_entry_id=other_entry.entry_id, connections={(dr.CONNECTION_BLUETOOTH, KITCHEN.upper())}
    )
    flow = await _start_flow(hass)

    result = await flow.async_step_assign_area({"area": "no_such_area"})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "assign_area"
    assert result["errors"] == {"base": "area_not_found"}
    assert devreg.async_get(device.id).area_id is None


async def test_fix_flow_assign_area_without_a_device_aborts(hass: HomeAssistant):
    """With no registry device to place, say so rather than claiming the repair is fixed."""
    flow = await _start_flow(hass)
    kitchen = ar.async_get(hass).async_create("Kitchen").id

    result = await flow.async_step_assign_area({"area": kitchen})

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "device_not_found"


async def test_fix_flow_ignore_after_the_repair_was_cleared(hass: HomeAssistant):
    """If the repair went away while the menu was open, ignoring it must not raise."""
    flow = await _start_flow(hass)
    ir.async_delete_issue(hass, DOMAIN, _issue_id(KITCHEN))

    result = await flow.async_step_ignore()

    # Not "ignored": nothing was, and the text for that sends the user looking for it.
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_resolved"
    assert _bermuda_issue_ids(hass) == set()


async def test_fix_flow_texts_still_name_the_scanner_after_the_repair_was_cleared(hass: HomeAssistant):
    """Our texts use a {scanner} placeholder, which must be filled even once the issue is gone."""
    flow = await _start_flow(hass)
    ir.async_delete_issue(hass, DOMAIN, _issue_id(KITCHEN))

    result = await flow.async_step_assign_area()

    assert result["description_placeholders"] == {"scanner": KITCHEN}


async def test_fix_flow_ignore_keeps_the_repair_but_ignored(hass: HomeAssistant):
    """The ignore action behaves like Home Assistant's own "Ignore" button."""
    flow = await _start_flow(hass)

    result = await flow.async_step_ignore()

    # An abort, so that the repairs flow manager does not delete the issue.
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "ignored"
    assert ir.async_get(hass).async_get_issue(DOMAIN, _issue_id(KITCHEN)).dismissed_version is not None
