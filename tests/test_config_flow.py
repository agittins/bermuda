"""Test Bermuda BLE Trilateration config flow."""

from __future__ import annotations

import re
from types import MethodType, SimpleNamespace
from unittest.mock import patch

from bluetooth_data_tools import monotonic_time_coarse
from homeassistant import config_entries
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant

# from homeassistant.core import HomeAssistant  # noqa: F401
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bermuda.config_flow import BermudaOptionsFlowHandler
from custom_components.bermuda.const import CONF_DEVICES
from custom_components.bermuda.const import CONF_EXCLUDED_SCANNERS
from custom_components.bermuda.const import CONF_RSSI_OFFSETS
from custom_components.bermuda.const import CONF_SAVE_AND_CLOSE
from custom_components.bermuda.const import CONF_SCANNER_INFO
from custom_components.bermuda.const import DEFAULT_ATTENUATION
from custom_components.bermuda.const import DEFAULT_REF_POWER
from custom_components.bermuda.const import DOMAIN
from custom_components.bermuda.const import NAME
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator
from custom_components.bermuda.util import rssi_to_metres

# from .const import MOCK_OPTIONS
from .const import MOCK_CONFIG
from .const import MOCK_OPTIONS_GLOBALS


# Here we simiulate a successful config flow from the backend.
# Note that we use the `bypass_get_data` fixture here because
# we want the config flow validation to succeed during the test.
async def test_successful_config_flow(hass, bypass_get_data):
    """Test a successful config flow."""
    # Initialize a config flow
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})

    # Check that the config flow shows the user form as the first step
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    # If a user were to enter `test_username` for username and `test_password`
    # for password, it would result in this function call
    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=MOCK_CONFIG)

    # Check that the config flow is complete and a new entry is created with
    # the input data
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == NAME
    assert result["data"] == {"source": "user"}
    assert result["options"] == {}
    assert result["result"]


# In this case, we want to simulate a failure during the config flow.
# We use the `error_on_get_data` mock instead of `bypass_get_data`
# (note the function parameters) to raise an Exception during
# validation of the input config.
async def test_failed_config_flow(hass, error_on_get_data):
    """Test a failed config flow due to credential validation failure."""

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], user_input=MOCK_CONFIG)

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result.get("errors") is None


# Our config flow also has an options flow, so we must test it as well.
async def test_options_flow(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """Test an options flow."""
    # Go through options flow
    result = await hass.config_entries.options.async_init(setup_bermuda_entry.entry_id)

    # Verify that the first options step is a user form
    assert result.get("type") == FlowResultType.MENU
    assert result.get("step_id") == "init"

    # select the globalopts menu option
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "globalopts"}
    )

    assert result.get("type") == FlowResultType.FORM
    assert result.get("step_id") == "globalopts"

    # Enter some fake data into the form
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input=MOCK_OPTIONS_GLOBALS,
    )

    # Verify that the flow finishes
    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert result.get("title") == NAME

    # Verify that the options were updated
    assert setup_bermuda_entry.options == MOCK_OPTIONS_GLOBALS


async def test_options_flow_excludescanners(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """Excluding scanners saves their addresses, and the reloaded coordinator honours them."""
    choices = {
        "aa:bb:cc:dd:ee:01": "Office proxy",
        "aa:bb:cc:dd:ee:02": "Kitchen repeater",
        "aa:bb:cc:dd:ee:03": "attic proxy",
    }
    with patch.object(BermudaDataUpdateCoordinator, "get_scanner_exclusion_choices", return_value=choices):
        result = await hass.config_entries.options.async_init(setup_bermuda_entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={"next_step_id": "excludescanners"}
        )

        assert result.get("type") == FlowResultType.FORM
        assert result.get("step_id") == "excludescanners"

        # Every scanner is offered, sorted by name (case-insensitively), and several can be chosen.
        (selector,) = result["data_schema"].schema.values()
        assert selector.config["multiple"] is True
        assert [option["value"] for option in selector.config["options"]] == [
            "aa:bb:cc:dd:ee:03",
            "aa:bb:cc:dd:ee:02",
            "aa:bb:cc:dd:ee:01",
        ]
        assert selector.config["options"][1]["label"] == "Kitchen repeater [AA:BB:CC:DD:EE:02]"

        excluded = ["aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:03"]
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input={CONF_EXCLUDED_SCANNERS: excluded}
        )

    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {CONF_EXCLUDED_SCANNERS: excluded}

    # Saving the options reloads the entry, building a new coordinator.
    await hass.async_block_till_done()
    assert setup_bermuda_entry.runtime_data.coordinator._excluded_scanners == frozenset(excluded)


async def test_options_flow_excludescanners_can_be_emptied(hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry):
    """Deselecting every scanner un-excludes them all, even if the key is then missing altogether."""
    saved = ["AA:BB:CC:DD:EE:02"]  # not in the normalised form, as a hand-edited entry might be
    hass.config_entries.async_update_entry(setup_bermuda_entry, options={CONF_EXCLUDED_SCANNERS: saved})
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(setup_bermuda_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "excludescanners"}
    )

    # The saved scanner is offered and pre-selected, though the backend doesn't know it right now.
    (key,) = result["data_schema"].schema
    (selector,) = result["data_schema"].schema.values()
    assert "aa:bb:cc:dd:ee:02" in [option["value"] for option in selector.config["options"]]
    assert key.description == {"suggested_value": ["aa:bb:cc:dd:ee:02"]}

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input={})

    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {CONF_EXCLUDED_SCANNERS: []}
    await hass.async_block_till_done()
    assert setup_bermuda_entry.runtime_data.coordinator._excluded_scanners == frozenset()


async def test_options_flow_keeps_an_exclusion_made_while_it_was_open(
    hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry
):
    """Saving other options must not write back an old list of excluded scanners.

    The flow works on a copy of the options taken when it was opened, and a
    scanner's repair can exclude that scanner in the meantime.
    """
    result = await hass.config_entries.options.async_init(setup_bermuda_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "globalopts"}
    )

    # Meanwhile, the repair excludes a scanner.
    hass.config_entries.async_update_entry(setup_bermuda_entry, options={CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:02"]})
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input=MOCK_OPTIONS_GLOBALS)

    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {**MOCK_OPTIONS_GLOBALS, CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:02"]}


async def test_options_flow_excludescanners_keeps_an_exclusion_made_while_it_was_open(
    hass: HomeAssistant, setup_bermuda_entry: MockConfigEntry
):
    """The Exclude Scanners step only removes scanners the user was shown and deselected."""
    hass.config_entries.async_update_entry(
        setup_bermuda_entry, options={CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"]}
    )
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(setup_bermuda_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={"next_step_id": "excludescanners"}
    )

    # Meanwhile, the repair excludes a third scanner.
    hass.config_entries.async_update_entry(
        setup_bermuda_entry,
        options={CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:03"]},
    )
    await hass.async_block_till_done()

    # The user deselects the second one, of the two they were shown.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input={CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:01"]}
    )

    assert result.get("type") == FlowResultType.CREATE_ENTRY
    assert setup_bermuda_entry.options == {CONF_EXCLUDED_SCANNERS: ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:03"]}


def _fake_scanners() -> list[SimpleNamespace]:
    """
    Scanners deliberately listed in neither name nor distance order.

    hist_rssi is what each scanner has recorded for the device being calibrated:
    hist_rssi[0] is the most recent reading, and None means the scanner has not
    seen the device at all.
    """
    now = monotonic_time_coarse()
    return [
        SimpleNamespace(address="aa:bb:cc:dd:ee:03", name="Scanner C", last_seen=now, hist_rssi=[-70, -50]),
        SimpleNamespace(address="aa:bb:cc:dd:ee:01", name="scanner a", last_seen=now, hist_rssi=[-60]),
        SimpleNamespace(address="aa:bb:cc:dd:ee:04", name="Scanner D", last_seen=now, hist_rssi=[-50, -90]),
        SimpleNamespace(address="aa:bb:cc:dd:ee:06", name="Scanner F", last_seen=now, hist_rssi=[-60]),
        SimpleNamespace(address="aa:bb:cc:dd:ee:05", name="Scanner E", last_seen=now, hist_rssi=[]),
        SimpleNamespace(address="aa:bb:cc:dd:ee:02", name="Scanner B", last_seen=now, hist_rssi=None),
    ]


def _fake_coordinator(scanners: list[SimpleNamespace]) -> SimpleNamespace:
    """A minimal stand-in coordinator that still uses the real scanner-summary methods."""
    coordinator = SimpleNamespace(
        devices={scanner.address: scanner for scanner in scanners},
        # Lists rather than sets so that the "unsorted" order is deterministic.
        scanner_list=[scanner.address for scanner in scanners],
        get_scanners=scanners,
    )
    for method in ("get_active_scanner_summary", "count_active_scanners", "count_active_devices"):
        setattr(coordinator, method, MethodType(getattr(BermudaDataUpdateCoordinator, method), coordinator))
    return coordinator


def test_active_scanner_summary_sorted_by_name():
    """The scanner summary (used for the status table) is sorted by name, see #758."""
    coordinator = _fake_coordinator(_fake_scanners())
    names = [scanner["name"] for scanner in coordinator.get_active_scanner_summary()]
    assert names == ["scanner a", "Scanner B", "Scanner C", "Scanner D", "Scanner E", "Scanner F"]


async def test_options_flow_calibration2_scanner_sorting(hass: HomeAssistant):
    """
    Scanners are shown in a predictable order in the options flow, see #758.

    - the scanner status table on the options menu is sorted by name
    - the rssi offset edit list is sorted by name
    - the calibration results table is sorted by most recent distance, nearest first
    """
    scanners = _fake_scanners()
    coordinator = _fake_coordinator(scanners)
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test", title=NAME)
    config_entry.add_to_hass(hass)
    config_entry.runtime_data = SimpleNamespace(coordinator=coordinator)

    flow = BermudaOptionsFlowHandler(config_entry)
    flow.hass = hass
    flow.handler = config_entry.entry_id

    # Options menu: scanner status table sorted by name
    result = await flow.async_step_init()
    assert result.get("type") == FlowResultType.MENU
    status_names = re.findall(r"^\| (.+?)\| \[", result["description_placeholders"]["status"], re.MULTILINE)
    assert status_names == ["scanner a", "Scanner B", "Scanner C", "Scanner D", "Scanner E", "Scanner F"]

    # Calibration 2: the editable offsets are sorted by name
    result = await flow.async_step_calibration2_scanners()
    assert result.get("type") == FlowResultType.FORM
    scanner_info_default = next(
        key.default() for key in result["data_schema"].schema if key.schema == CONF_SCANNER_INFO
    )
    assert list(scanner_info_default) == ["scanner a", "Scanner B", "Scanner C", "Scanner D", "Scanner E", "Scanner F"]

    # Submit (without saving) to get the results table, sorted by most recent distance.
    device = SimpleNamespace(
        get_scanner=lambda address: (
            None if (hist := coordinator.devices[address].hist_rssi) is None else SimpleNamespace(hist_rssi=hist)
        )
    )
    # Submit with offsets in reverse name order; the form should redisplay them in name order.
    submitted_scanner_info = dict(reversed(list(scanner_info_default.items())))
    with patch.object(BermudaOptionsFlowHandler, "_get_bermuda_device_from_registry", return_value=device):
        result = await flow.async_step_calibration2_scanners(
            user_input={
                CONF_DEVICES: "some_device_registry_id",
                CONF_SCANNER_INFO: submitted_scanner_info,
                CONF_SAVE_AND_CLOSE: False,
            }
        )
    assert result.get("type") == FlowResultType.FORM
    scanner_info_default = next(
        key.default() for key in result["data_schema"].schema if key.schema == CONF_SCANNER_INFO
    )
    assert list(scanner_info_default) == ["scanner a", "Scanner B", "Scanner C", "Scanner D", "Scanner E", "Scanner F"]

    results_rows = re.findall(r"^\|([^|]+)\|", result["description_placeholders"]["suffix"], re.MULTILINE)
    # Header row first, then nearest to furthest. Scanner B has not seen the device so is not shown,
    # and Scanner E has no history so sorts last. Scanner F has the same latest distance as scanner a,
    # so the name tie-breaker should put scanner a first.
    assert results_rows == [
        " Scanner ",
        "---",
        "Scanner D",
        "scanner a",
        "Scanner F",
        "Scanner C",
        "Scanner E",
    ]


async def test_calibration2_preview_uses_saved_offset_for_omitted_scanner(hass: HomeAssistant):
    """The distance preview must use the same offsets as the form, see #836 review."""
    scanners = _fake_scanners()
    coordinator = _fake_coordinator(scanners)
    scanner_a = scanners[1]  # "scanner a", with a saved offset that is not submitted
    saved_offset = -20
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data=MOCK_CONFIG,
        options={CONF_RSSI_OFFSETS: {scanner_a.address: saved_offset}},
        entry_id="test-preview-offsets",
        title=NAME,
    )
    config_entry.add_to_hass(hass)
    config_entry.runtime_data = SimpleNamespace(coordinator=coordinator)

    flow = BermudaOptionsFlowHandler(config_entry)
    flow.hass = hass
    flow.handler = config_entry.entry_id
    await flow.async_step_init()

    device = SimpleNamespace(
        get_scanner=lambda address: (
            None if (hist := coordinator.devices[address].hist_rssi) is None else SimpleNamespace(hist_rssi=hist)
        )
    )

    # Omit scanner a from the submission: the form falls back to its saved offset.
    with patch.object(BermudaOptionsFlowHandler, "_get_bermuda_device_from_registry", return_value=device):
        result = await flow.async_step_calibration2_scanners(
            user_input={
                CONF_DEVICES: "some_device_registry_id",
                CONF_SCANNER_INFO: {"Scanner C": 0},
                CONF_SAVE_AND_CLOSE: False,
            }
        )

    assert result.get("type") == FlowResultType.FORM
    defaults = next(key.default() for key in result["data_schema"].schema if key.schema == CONF_SCANNER_INFO)
    assert defaults[scanner_a.name] == saved_offset

    expected_distance = rssi_to_metres(
        scanner_a.hist_rssi[0] + saved_offset,
        DEFAULT_REF_POWER,
        DEFAULT_ATTENUATION,
    )
    row = next(
        line
        for line in result["description_placeholders"]["suffix"].splitlines()
        if line.startswith(f"|{scanner_a.name}|")
    )
    displayed_distance = row.split("|")[2].strip().strip("`").strip()
    assert displayed_distance == f"{expected_distance:.2f}"
