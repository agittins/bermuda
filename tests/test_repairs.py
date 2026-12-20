"""Tests for Bermuda's repairs: one fixable repair per scanner that lacks an area."""

from __future__ import annotations

from types import SimpleNamespace

from homeassistant.components.repairs import ConfirmRepairFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bermuda.const import CONF_EXCLUDED_SCANNERS
from custom_components.bermuda.const import CONF_MAX_RADIUS
from custom_components.bermuda.const import DOMAIN
from custom_components.bermuda.const import REPAIR_SCANNER_WITHOUT_AREA
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator
from custom_components.bermuda.repairs import ExcludeScannerRepairFlow
from custom_components.bermuda.repairs import async_create_fix_flow

KITCHEN = "aa:bb:cc:dd:ee:01"
ATTIC = "aa:bb:cc:dd:ee:02"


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


async def test_fix_flow_is_chosen_by_issue(hass: HomeAssistant):
    """The exclude flow is used for area repairs; anything else just gets a confirmation."""
    flow = await async_create_fix_flow(hass, _issue_id(KITCHEN), {"address": KITCHEN})
    assert isinstance(flow, ExcludeScannerRepairFlow)

    assert isinstance(await async_create_fix_flow(hass, "something_else", None), ConfirmRepairFlow)
    assert isinstance(await async_create_fix_flow(hass, _issue_id(KITCHEN), None), ConfirmRepairFlow)


async def test_fix_flow_excludes_the_scanner(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """Fixing the repair adds that scanner to the excluded scanners, keeping other options."""
    assert await async_setup_component(hass, "repairs", {})
    hass.config_entries.async_update_entry(
        setup_bermuda_entry, options={CONF_MAX_RADIUS: 12.0, CONF_EXCLUDED_SCANNERS: [ATTIC]}
    )
    await hass.async_block_till_done()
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

    flow = await async_create_fix_flow(hass, _issue_id(KITCHEN), {"address": KITCHEN.upper()})
    flow.hass = hass
    flow.handler = DOMAIN
    flow.issue_id = _issue_id(KITCHEN)

    result = await flow.async_step_init()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"scanner": "Kitchen repeater"}
    # Nothing is changed until the user confirms.
    assert setup_bermuda_entry.options[CONF_EXCLUDED_SCANNERS] == [ATTIC]

    result = await flow.async_step_confirm({})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {CONF_MAX_RADIUS: 12.0, CONF_EXCLUDED_SCANNERS: [KITCHEN, ATTIC]}

    # The options change reloads the entry, and the new coordinator honours it.
    await hass.async_block_till_done()
    assert setup_bermuda_entry.runtime_data.coordinator._excluded_scanners == frozenset({KITCHEN, ATTIC})
