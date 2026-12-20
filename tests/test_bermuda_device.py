"""
Tests for BermudaDevice class in bermuda_device.py.
"""

import json
import pytest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from homeassistant.components.bluetooth import BaseHaScanner, BaseHaRemoteScanner
from homeassistant.helpers.json import JSONEncoder
from custom_components.bermuda.bermuda_advert import BermudaAdvert
from custom_components.bermuda.bermuda_device import BermudaDevice
from custom_components.bermuda.const import ICON_DEFAULT_AREA, ICON_DEFAULT_FLOOR


@pytest.fixture
def mock_coordinator():
    """Fixture for mocking BermudaDataUpdateCoordinator."""
    coordinator = MagicMock()
    coordinator.options = {}
    coordinator.hass_version_min_2025_4 = True
    return coordinator


@pytest.fixture
def mock_scanner():
    """Fixture for mocking BaseHaScanner."""
    scanner = MagicMock(spec=BaseHaScanner)
    scanner.time_since_last_detection.return_value = 5.0
    scanner.source = "mock_source"
    return scanner


@pytest.fixture
def mock_remote_scanner():
    """Fixture for mocking BaseHaRemoteScanner."""
    scanner = MagicMock(spec=BaseHaRemoteScanner)
    scanner.time_since_last_detection.return_value = 5.0
    scanner.source = "mock_source"
    return scanner


@pytest.fixture
def bermuda_device(mock_coordinator):
    """Fixture for creating a BermudaDevice instance."""
    return BermudaDevice(address="AA:BB:CC:DD:EE:FF", coordinator=mock_coordinator)


@pytest.fixture
def bermuda_scanner(mock_coordinator):
    """Fixture for creating a BermudaDevice Scanner instance."""
    return BermudaDevice(address="11:22:33:44:55:66", coordinator=mock_coordinator)


def test_update_area_and_floor_reads_the_floor_level(bermuda_device):
    """floor_level comes from the floor registry entry (it used to be assigned to itself)."""
    bermuda_device.ar.async_get_area.return_value = SimpleNamespace(name="Loft", icon=None, floor_id="top")
    bermuda_device.fr.async_get_floor.return_value = SimpleNamespace(name="Top", icon=None, level=2)
    bermuda_device._update_area_and_floor("loft")
    assert (bermuda_device.area_id, bermuda_device.area_name) == ("loft", "Loft")
    assert (bermuda_device.floor_id, bermuda_device.floor_name, bermuda_device.floor_level) == ("top", "Top", 2)
    # An area without a floor clears the level along with the rest.
    bermuda_device.ar.async_get_area.return_value = SimpleNamespace(name="Yard", icon=None, floor_id=None)
    bermuda_device._update_area_and_floor("yard")
    assert (bermuda_device.floor_id, bermuda_device.floor_name, bermuda_device.floor_level) == (None, None, None)


def test_update_area_and_floor_with_a_deleted_area_clears_area_id(bermuda_device):
    """An area id that no longer resolves must not stay on the device."""
    bermuda_device.ar.async_get_area.return_value = SimpleNamespace(name="Loft", icon=None, floor_id="top")
    bermuda_device.fr.async_get_floor.return_value = SimpleNamespace(name="Top", icon=None, level=2)
    bermuda_device._update_area_and_floor("loft")
    bermuda_device.ar.async_get_area.return_value = None
    bermuda_device._update_area_and_floor("loft")
    assert bermuda_device.area is None
    assert bermuda_device.area_id is None
    assert bermuda_device.area_name.startswith("Invalid Area")
    assert (bermuda_device.floor_id, bermuda_device.floor_name, bermuda_device.floor_level) == (None, None, None)


def test_bermuda_device_initialization(bermuda_device):
    """Test BermudaDevice initialization."""
    assert bermuda_device.address == "aa:bb:cc:dd:ee:ff"
    assert bermuda_device.name.startswith("bermuda_")
    assert bermuda_device.area_icon == ICON_DEFAULT_AREA
    assert bermuda_device.floor_icon == ICON_DEFAULT_FLOOR
    assert bermuda_device.zone == "not_home"


def test_async_as_scanner_init(bermuda_scanner, mock_scanner):
    """Test async_as_scanner_init method."""
    bermuda_scanner.async_as_scanner_init(mock_scanner)
    assert bermuda_scanner._hascanner == mock_scanner
    assert bermuda_scanner.is_scanner is True
    assert bermuda_scanner.is_remote_scanner is False


def test_async_as_scanner_init_force_rereads_registry_entries(bermuda_scanner, mock_coordinator, mock_scanner):
    """A forced init on a known scanner re-reads its registry entries.

    Changing a proxy's area in Home Assistant does not replace its scanner
    object, so an init that only reacts to a new object never saw the change
    (agittins/bermuda#856).
    """
    with patch.object(bermuda_scanner, "async_as_scanner_resolve_device_entries") as resolve:
        bermuda_scanner.async_as_scanner_init(mock_scanner)
        assert resolve.call_count == 1  # first set-up

        bermuda_scanner.async_as_scanner_init(mock_scanner)
        assert resolve.call_count == 1  # same object, not forced: nothing to do

        bermuda_scanner.async_as_scanner_init(mock_scanner, force=True)
        assert resolve.call_count == 2  # forced: read the registry again

    # Re-reading must not announce the scanner as new again.
    assert mock_coordinator.scanner_list_add.call_count == 1


def test_scanner_resolves_wifi_mac_before_announcing(bermuda_scanner, mock_coordinator, mock_remote_scanner):
    """The roster-changed signal must see the scanner's resolved wifi mac.

    scanner_list_add() dispatches SIGNAL_SCANNERS_CHANGED, and the sensor platform
    skips scanners whose wifi mac is still None. A scanner that registers after
    startup gets no other signal, so announcing it before resolving left it
    without per-scanner entities until a reload.
    """
    wifi_mac = "11:22:33:44:55:64"
    mock_coordinator.dr.async_get_devices.return_value = [
        SimpleNamespace(
            id="shelly_device",
            name="Shelly",
            name_by_user=None,
            area_id=None,
            connections={("mac", wifi_mac)},
        )
    ]
    seen_at_announce = []
    mock_coordinator.scanner_list_add.side_effect = lambda scanner: seen_at_announce.append(scanner.address_wifi_mac)

    bermuda_scanner.async_as_scanner_init(mock_remote_scanner)

    assert seen_at_announce == [wifi_mac]


def _registry_device(device_id, config_entry_id, area_id, connections):
    return SimpleNamespace(
        id=device_id,
        name=device_id,
        name_by_user=None,
        area_id=area_id,
        config_entry_id=config_entry_id,
        connections=connections,
    )


@pytest.mark.parametrize("own_device_first", [True, False])
def test_scanner_area_is_not_hidden_by_bermudas_own_device(
    bermuda_scanner, mock_coordinator, mock_scanner, own_device_first
):
    """Bermuda's own area-less device for a scanner must not hide the scanner's area.

    Bermuda's per-scanner entities give it a registry device of its own, with
    both the bluetooth and mac connections. Whether that device or the
    bluetooth integration's came last in the lookup decided which one supplied
    the area, so a local adaptor with an area could be reported as having none
    - and differently from one start to the next.
    """
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    bt_device = _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")})
    own_device = _registry_device(
        "own", "bermuda_entry", None, {("bluetooth", "11:22:33:44:55:66"), ("mac", "11:22:33:44:55:66")}
    )
    devices = [own_device, bt_device] if own_device_first else [bt_device, own_device]
    mock_coordinator.dr.async_get_devices.return_value = devices

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")
    assert bermuda_scanner.entry_id == "bt"


def test_scanner_area_falls_back_to_bermudas_own_device(bermuda_scanner, mock_coordinator, mock_scanner):
    """An area the user set on Bermuda's own device still counts when no other has one."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("bt", "bluetooth_entry", None, {("bluetooth", "11:22:33:44:55:66")}),
        _registry_device("own", "bermuda_entry", "kitchen", {("bluetooth", "11:22:33:44:55:66")}),
    ]

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("kitchen")
    # The area came from our own device, which is not the scanner's entry_id, so
    # it has to be tracked separately for its removal to be noticed.
    assert bermuda_scanner.entry_id == "bt"
    assert bermuda_scanner.scanner_devreg_ids == ["bt", "own"]


def test_scanner_with_only_bermudas_own_device_still_resolves(bermuda_scanner, mock_coordinator, mock_scanner):
    """If our own device is all the registry has, use it as before rather than failing."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("own", "bermuda_entry", "kitchen", {("bluetooth", "11:22:33:44:55:66")}),
    ]

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("kitchen")
    assert bermuda_scanner.entry_id == "own"


@pytest.mark.parametrize("area_less_first", [True, False])
def test_scanner_area_does_not_depend_on_the_order_of_matches(
    bermuda_scanner, mock_coordinator, mock_scanner, area_less_first
):
    """With two matches of a kind, the one that has an area supplies it, whichever comes last."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    with_area = _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")})
    without_area = _registry_device("bt_alt", "bluetooth_entry", None, {("bluetooth", "11:22:33:44:55:67")})
    devices = [without_area, with_area] if area_less_first else [with_area, without_area]
    mock_coordinator.dr.async_get_devices.return_value = devices

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")


@pytest.mark.parametrize("exact_first", [True, False])
def test_scanner_area_prefers_the_device_with_its_exact_address(
    bermuda_scanner, mock_coordinator, mock_scanner, exact_first
):
    """When two matches of a kind both have an area, the choice is the same in any order."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    # "a" sorts first, so the exact address must be what decides this, not the id.
    alternate = _registry_device("a", "bluetooth_entry", "hall", {("bluetooth", "11:22:33:44:55:67")})
    exact = _registry_device("b", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")})
    mock_coordinator.dr.async_get_devices.return_value = [exact, alternate] if exact_first else [alternate, exact]

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")


@pytest.mark.parametrize("first_created_first", [True, False])
def test_scanner_area_tie_is_broken_by_device_id(bermuda_scanner, mock_coordinator, mock_scanner, first_created_first):
    """Two mac matches with areas, neither on the exact address: the lowest id wins, in any order.

    This is a proxy that a router integration also lists by its ethernet mac.
    """
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    esphome = _registry_device("1_esphome", "esphome_entry", "kitchen", {("mac", "11:22:33:44:55:64")})
    router = _registry_device("2_router", "router_entry", "rack", {("mac", "11:22:33:44:55:67")})
    bluetooth = _registry_device("3_bt", "bluetooth_entry", None, {("bluetooth", "11:22:33:44:55:66")})
    others = [esphome, router] if first_created_first else [router, esphome]
    mock_coordinator.dr.async_get_devices.return_value = [*others, bluetooth]

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("kitchen")


def test_scanner_exact_address_match_ignores_case(mock_coordinator, mock_scanner):
    """The registry stores bluetooth addresses in upper case, and ours is lower case."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    scanner = BermudaDevice(address="AA:BB:CC:DD:EE:F6", coordinator=mock_coordinator)
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("a", "bluetooth_entry", "hall", {("bluetooth", "AA:BB:CC:DD:EE:F7")}),
        _registry_device("b", "bluetooth_entry", "storage", {("bluetooth", "AA:BB:CC:DD:EE:F6")}),
    ]

    with patch.object(scanner, "_update_area_and_floor") as update_area:
        scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")


def test_scanner_shared_device_on_older_cores_is_not_treated_as_our_own(
    bermuda_scanner, mock_coordinator, mock_scanner
):
    """Before devices were per config entry, ours was shared with the other integrations.

    Such a device carries the real area and must be used as it always was. Only
    a device that is Bermuda's alone is set aside.
    """
    mock_coordinator.config_entry.entry_id = "bermuda_entry"

    def _old_core_device(device_id, config_entries, area_id):
        return SimpleNamespace(
            id=device_id,
            name=device_id,
            name_by_user=None,
            area_id=area_id,
            config_entries=config_entries,
            connections={("bluetooth", "11:22:33:44:55:66")},
        )

    shared = _old_core_device("shared", {"bluetooth_entry", "bermuda_entry"}, "storage")
    assert bermuda_scanner._is_own_devreg_device(shared) is False
    assert bermuda_scanner._is_own_devreg_device(_old_core_device("ours", {"bermuda_entry"}, None)) is True

    mock_coordinator.dr.async_get_devices.return_value = [shared]
    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")
    assert bermuda_scanner.entry_id == "shared"


def test_scanner_keeps_a_name_the_user_gave_bermudas_own_device(bermuda_scanner, mock_coordinator, mock_scanner):
    """Setting our own device aside must not drop a name the user gave it."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    bt_device = _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")})
    own_device = _registry_device("own", "bermuda_entry", None, {("mac", "11:22:33:44:55:66")})
    own_device.name_by_user = "Office dongle"
    mock_coordinator.dr.async_get_devices.return_value = [bt_device, own_device]

    bermuda_scanner.async_as_scanner_init(mock_scanner)
    assert bermuda_scanner.name_by_user == "Office dongle"

    # ...but a name set on the bluetooth integration's device comes first, as before.
    bt_device.name_by_user = "Server adaptor"
    bermuda_scanner.async_as_scanner_init(mock_scanner, force=True)
    assert bermuda_scanner.name_by_user == "Server adaptor"


def test_scanner_entry_id_does_not_keep_a_removed_device(bermuda_scanner, mock_coordinator, mock_scanner):
    """When the device behind entry_id goes, entry_id moves to one that is still there."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    bt_device = _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")})
    esphome = _registry_device("esphome", "esphome_entry", "storage", {("mac", "11:22:33:44:55:64")})
    mock_coordinator.dr.async_get_devices.return_value = [bt_device, esphome]
    bermuda_scanner.async_as_scanner_init(mock_scanner)
    assert bermuda_scanner.entry_id == "bt"

    mock_coordinator.dr.async_get_devices.return_value = [esphome]
    bermuda_scanner.async_as_scanner_init(mock_scanner, force=True)

    assert bermuda_scanner.entry_id == "esphome"


@pytest.mark.parametrize("exact_first", [True, False])
def test_scanner_bluetooth_device_choice_does_not_depend_on_order(
    bermuda_scanner, mock_coordinator, mock_scanner, exact_first
):
    """With two bluetooth matches, the name, entry_id and address come from the same one in any order."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    alternate = _registry_device("a", "bluetooth_entry", None, {("bluetooth", "11:22:33:44:55:67")})
    alternate.name_by_user = "Alternate"
    exact = _registry_device("b", "bluetooth_entry", None, {("bluetooth", "11:22:33:44:55:66")})
    exact.name_by_user = "Exact"
    mock_coordinator.dr.async_get_devices.return_value = [exact, alternate] if exact_first else [alternate, exact]

    bermuda_scanner.async_as_scanner_init(mock_scanner)

    assert bermuda_scanner.entry_id == "b"
    assert bermuda_scanner.name_by_user == "Exact"
    assert bermuda_scanner.address_ble_mac == "11:22:33:44:55:66"
    assert bermuda_scanner.unique_id == "11:22:33:44:55:66"


def test_scanner_area_prefers_bluetooth_device_over_mac_device(bermuda_scanner, mock_coordinator, mock_scanner):
    """The existing bluetooth-before-mac priority for the area is kept."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")}),
        _registry_device("esphome", "esphome_entry", "kitchen", {("mac", "11:22:33:44:55:64")}),
    ]

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_init(mock_scanner)

    update_area.assert_called_once_with("storage")


def test_scanner_keeps_wifi_mac_known_only_to_bermudas_own_device(
    bermuda_scanner, mock_coordinator, mock_remote_scanner
):
    """Setting our own device aside must not lose the mac that only it carries.

    A remote scanner's per-scanner entities wait for its wifi mac, and the
    scanner's unique_id is built from it. When no other integration lists a
    mac for the scanner, keep using the one on our own device.
    """
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")}),
        _registry_device(
            "own", "bermuda_entry", None, {("bluetooth", "11:22:33:44:55:66"), ("mac", "11:22:33:44:55:64")}
        ),
    ]

    bermuda_scanner.async_as_scanner_init(mock_remote_scanner)

    assert bermuda_scanner.address_wifi_mac == "11:22:33:44:55:64"
    assert bermuda_scanner.unique_id == "11:22:33:44:55:64"
    assert bermuda_scanner.entry_id == "bt"


def test_scanner_prefers_another_integrations_mac_over_our_own(bermuda_scanner, mock_coordinator, mock_remote_scanner):
    """A mac from ESPHome / Shelly still wins over whatever our own device carries."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("esphome", "esphome_entry", "kitchen", {("mac", "11:22:33:44:55:64")}),
        _registry_device("own", "bermuda_entry", None, {("mac", "11:22:33:44:55:66")}),
    ]

    bermuda_scanner.async_as_scanner_init(mock_remote_scanner)

    assert bermuda_scanner.address_wifi_mac == "11:22:33:44:55:64"


def test_scanner_area_is_cleared_when_its_registry_devices_are_gone(bermuda_scanner, mock_coordinator, mock_scanner):
    """Once no registry device is left for a scanner, it must not keep the old area."""
    mock_coordinator.config_entry.entry_id = "bermuda_entry"
    mock_coordinator.dr.async_get_devices.return_value = [
        _registry_device("bt", "bluetooth_entry", "storage", {("bluetooth", "11:22:33:44:55:66")}),
    ]
    bermuda_scanner.async_as_scanner_init(mock_scanner)
    bermuda_scanner.area_id = "storage"  # what the (mocked) area registry would have given us

    mock_coordinator.dr.async_get_devices.return_value = []
    bermuda_scanner.async_as_scanner_init(mock_scanner, force=True)

    assert bermuda_scanner.area_id is None
    assert bermuda_scanner.entry_id is None
    assert bermuda_scanner.scanner_devreg_ids == []


def test_async_as_scanner_update(bermuda_scanner, mock_scanner):
    """Test async_as_scanner_update method."""
    bermuda_scanner.async_as_scanner_update(mock_scanner)
    assert bermuda_scanner.last_seen > 0


def test_async_as_scanner_get_stamp(bermuda_scanner, mock_scanner, mock_remote_scanner):
    """Test async_as_scanner_get_stamp method."""
    bermuda_scanner.async_as_scanner_init(mock_scanner)
    bermuda_scanner.stamps = {"AA:BB:CC:DD:EE:FF": 123.45}

    stamp = bermuda_scanner.async_as_scanner_get_stamp("AA:bb:CC:DD:EE:FF")
    assert stamp is None

    bermuda_scanner.async_as_scanner_init(mock_remote_scanner)

    stamp = bermuda_scanner.async_as_scanner_get_stamp("AA:bb:CC:DD:EE:FF")
    assert stamp == 123.45

    stamp = bermuda_scanner.async_as_scanner_get_stamp("AA:BB:CC:DD:E1:FF")
    assert stamp is None


def test_make_name(bermuda_device):
    """Test make_name method."""
    bermuda_device.name_by_user = "Custom Name"
    name = bermuda_device.make_name()
    assert name == "Custom Name"
    assert bermuda_device.name == "Custom Name"


def test_process_advertisement(bermuda_device, bermuda_scanner):
    """Test process_advertisement method."""
    advertisement_data = MagicMock()
    bermuda_device.process_advertisement(bermuda_scanner, advertisement_data)
    assert len(bermuda_device.adverts) == 1


# def test_process_manufacturer_data(bermuda_device):
#     """Test process_manufacturer_data method."""
#     mock_advert = MagicMock()
#     mock_advert.service_uuids = ["0000abcd-0000-1000-8000-00805f9b34fb"]
#     mock_advert.manufacturer_data = [{"004C": b"\x02\x15"}]
#     bermuda_device.process_manufacturer_data(mock_advert)
#     assert bermuda_device.manufacturer == "Apple Inc."


def test_to_dict(bermuda_device):
    """Test to_dict method."""
    device_dict = bermuda_device.to_dict()
    assert isinstance(device_dict, dict)
    assert device_dict["address"] == "aa:bb:cc:dd:ee:ff"


def test_to_dict_is_json_serialisable_with_area_advert(bermuda_device, bermuda_scanner):
    """to_dict() output must be JSON-serialisable, including area_advert.

    Regression test: to_dict() passed the area_advert BermudaAdvert object
    through unconverted. That happened to survive JSON encoding only because
    BermudaAdvert subclassed dict (it serialised as a useless empty {}).
    Once that unused dict base was removed, the dump_devices service call and
    the config-entry diagnostics download - which both serialise this output -
    failed outright with "Unable to serialize to JSON. Bad data found at
    $.service_response.<device>.area_advert".
    """
    advertisement_data = MagicMock()
    bermuda_device.process_advertisement(bermuda_scanner, advertisement_data)
    advert = next(iter(bermuda_device.adverts.values()))
    bermuda_device.area_advert = advert

    device_dict = bermuda_device.to_dict()

    # The advert must be reduced to an identifying string, not passed through
    # as a BermudaAdvert object (which the JSON encoder cannot handle, and
    # which the old dict-subclass behaviour silently rendered as an empty {}).
    assert isinstance(device_dict["area_advert"], str)
    assert device_dict["area_advert"] == repr(advert)

    # That field must survive the encoder HA serialises service responses with.
    json.dumps(device_dict["area_advert"], cls=JSONEncoder)


def test_repr(bermuda_device):
    """Test __repr__ method."""
    repr_str = repr(bermuda_device)
    assert repr_str == f"{bermuda_device.name} [{bermuda_device.address}]"


def test_irk_device_is_seeded_from_the_sighting_core_already_holds(mock_coordinator):
    """After a restart core only calls back on the next delivered advert, which
    can be minutes away for a phone whose payload has not changed. A new IRK
    device takes the current address core already knows."""
    info = MagicMock()
    info.address = "4A:BB:CC:DD:EE:FF"
    with patch("custom_components.bermuda.bermuda_device.pble_coordinator") as pble:
        pble.async_last_service_info.return_value = info
        device = BermudaDevice(address="0123456789abcdef0123456789abcdef", coordinator=mock_coordinator)
    assert device.metadevice_sources == ["4a:bb:cc:dd:ee:ff"]


def test_irk_device_with_nothing_heard_yet_starts_empty(mock_coordinator):
    with patch("custom_components.bermuda.bermuda_device.pble_coordinator") as pble:
        pble.async_last_service_info.return_value = None
        device = BermudaDevice(address="0123456789abcdef0123456789abcdef", coordinator=mock_coordinator)
    assert device.metadevice_sources == []


@pytest.mark.parametrize("modern_registry", [True, False])
def test_scanner_resolves_devices_through_public_lookup(
    bermuda_scanner, mock_coordinator, mock_scanner, modern_registry
):
    """Resolve scanner device entries without the deprecated `devices` mapping."""
    entry = SimpleNamespace(
        id="bluetooth_device",
        connections={("bluetooth", "11:22:33:44:55:66")},
        identifiers=set(),
        name="Bluetooth scanner",
        name_by_user=None,
        area_id="living_room",
    )
    lookup = MagicMock(return_value=[entry])
    if modern_registry:
        # No `devices` attribute at all: any legacy access would raise here.
        registry = SimpleNamespace(async_get_devices=lookup)
    else:
        registry = SimpleNamespace(devices=SimpleNamespace(get_entries=lookup))
    mock_coordinator.dr = registry
    bermuda_scanner._hascanner = mock_scanner

    with patch.object(bermuda_scanner, "_update_area_and_floor") as update_area:
        bermuda_scanner.async_as_scanner_resolve_device_entries()

    lookup.assert_called_once()
    assert bermuda_scanner.entry_id == "bluetooth_device"
    assert bermuda_scanner.name_devreg == "Bluetooth scanner"
    update_area.assert_called_once_with("living_room")


def test_metadevice_does_not_recalculate_its_sources_adverts(mock_coordinator, bermuda_scanner):
    """Each advert is calculated once per update cycle, even when a metadevice shares it.

    update_metadevices() copies a source device's advert *objects* into the metadevice,
    and both devices are in coordinator.devices. If both calculated the shared advert,
    it would add two history entries per cycle and halve the smoothing window.
    """
    source = BermudaDevice(address="AA:BB:CC:DD:EE:01", coordinator=mock_coordinator)
    source.process_advertisement(bermuda_scanner, MagicMock())
    with patch("custom_components.bermuda.bermuda_device.pble_coordinator"):
        metadevice = BermudaDevice(address="0123456789abcdef0123456789abcdef", coordinator=mock_coordinator)
    metadevice.adverts.update(source.adverts)  # as update_metadevices() does
    (shared,) = source.adverts.values()

    with patch.object(BermudaAdvert, "calculate_data", autospec=True) as calculate:
        source.calculate_data()
        metadevice.calculate_data()

    assert [call.args[0] for call in calculate.call_args_list] == [shared]
