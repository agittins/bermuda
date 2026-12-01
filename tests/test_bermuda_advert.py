"""
Tests for BermudaAdvert class in bermuda_advert.py.
"""

import logging
import pytest
from unittest.mock import MagicMock, patch
from custom_components.bermuda.bermuda_advert import BermudaAdvert, dumpable_property
from custom_components.bermuda.bermuda_device import BermudaDevice
from bleak.backends.scanner import AdvertisementData
from custom_components.bermuda.const import CONF_ATTENUATION
from custom_components.bermuda.const import CONF_MAX_VELOCITY
from custom_components.bermuda.const import CONF_REF_POWER
from custom_components.bermuda.const import CONF_RSSI_OFFSETS
from custom_components.bermuda.const import CONF_SMOOTHING_SAMPLES


@pytest.fixture
def mock_parent_device():
    """Fixture for mocking the parent BermudaDevice."""
    device = MagicMock(spec=BermudaDevice)
    device.address = "aa:bb:cc:dd:ee:ff"
    device.ref_power = -59
    device.name_bt_local_name = None
    device.name = "mock parent name"
    return device


@pytest.fixture
def mock_scanner_device():
    """Fixture for mocking the scanner BermudaDevice."""
    scanner = MagicMock(spec=BermudaDevice)
    scanner.address = "11:22:33:44:55:66"
    scanner.name = "Mock Scanner"
    scanner.area_id = "server_room"
    scanner.area_name = "server room"
    scanner.is_remote_scanner = True
    scanner.last_seen = 0.0
    scanner.stamps = {"AA:BB:CC:DD:EE:FF": 123.45}
    scanner.async_as_scanner_get_stamp.return_value = 123.45
    return scanner


@pytest.fixture
def mock_advertisement_data():
    """Fixture for mocking AdvertisementData."""
    advert = MagicMock(spec=AdvertisementData)
    advert.rssi = -70
    advert.tx_power = -20
    advert.local_name = "Mock advert Local Name"
    advert.name = "Mock advert name"
    advert.manufacturer_data = {76: b"\x02\x15"}
    advert.service_data = {"0000abcd-0000-1000-8000-00805f9b34fb": b"\x01\x02"}
    advert.service_uuids = ["0000abcd-0000-1000-8000-00805f9b34fb"]
    return advert


@pytest.fixture
def bermuda_advert(mock_parent_device, mock_advertisement_data, mock_scanner_device):
    """Fixture for creating a BermudaAdvert instance."""
    # Use the real option constants: literal "CONF_*" strings leave these
    # settings as None on the advert, which can hide bugs or raise on
    # comparison with a measured velocity.
    options = {
        CONF_RSSI_OFFSETS: {"11:22:33:44:55:66": 5},
        CONF_REF_POWER: -59,
        CONF_ATTENUATION: 2.0,
        CONF_MAX_VELOCITY: 3.0,
        CONF_SMOOTHING_SAMPLES: 5,
    }
    ba = BermudaAdvert(
        parent_device=mock_parent_device,
        advertisementdata=mock_advertisement_data,
        options=options,
        scanner_device=mock_scanner_device,
    )
    return ba


def test_advert_reads_scanner_name_and_area_through(bermuda_advert, mock_scanner_device):
    """A scanner moved or renamed shows on its live adverts at once, not at the next rebuild."""
    assert bermuda_advert.name == "Mock Scanner"
    assert (bermuda_advert.area_id, bermuda_advert.area_name) == ("server_room", "server room")
    mock_scanner_device.name = "Renamed Scanner"
    mock_scanner_device.area_id = "garage"
    mock_scanner_device.area_name = "Garage"
    assert bermuda_advert.name == "Renamed Scanner"
    assert (bermuda_advert.area_id, bermuda_advert.area_name) == ("garage", "Garage")


def test_bermuda_advert_initialization(bermuda_advert):
    """Test BermudaAdvert initialization."""
    assert bermuda_advert.device_address == "aa:bb:cc:dd:ee:ff"
    assert bermuda_advert.scanner_address == "11:22:33:44:55:66"
    assert bermuda_advert.ref_power == -59
    assert bermuda_advert.stamp == 123.45
    assert bermuda_advert.rssi == -70


def test_apply_new_scanner(bermuda_advert, mock_scanner_device):
    """Test apply_new_scanner method."""
    bermuda_advert.apply_new_scanner(mock_scanner_device)
    assert bermuda_advert.scanner_device == mock_scanner_device
    assert bermuda_advert.scanner_sends_stamps is True


def test_update_advertisement(bermuda_advert, mock_advertisement_data, mock_scanner_device):
    """Test update_advertisement method."""
    bermuda_advert.update_advertisement(mock_advertisement_data, mock_scanner_device)
    assert bermuda_advert.rssi == -70
    assert bermuda_advert.tx_power == -20
    assert bermuda_advert.local_name[0][0] == "Mock advert Local Name"
    assert bermuda_advert.manufacturer_data[0][76] == b"\x02\x15"
    assert bermuda_advert.service_data[0]["0000abcd-0000-1000-8000-00805f9b34fb"] == b"\x01\x02"


def test_set_ref_power(bermuda_advert):
    """Test set_ref_power method."""
    new_distance = bermuda_advert.set_ref_power(-65)
    assert bermuda_advert.ref_power == -65
    assert new_distance is not None


def test_calculate_data_device_arrived(bermuda_advert):
    """Test calculate_data method when device arrives."""
    bermuda_advert.new_stamp = 123.45
    bermuda_advert.rssi_distance_raw = 5.0
    bermuda_advert.calculate_data()
    assert bermuda_advert.rssi_distance == 5.0


def test_calculate_data_device_away(bermuda_advert, monkeypatch):
    """Test calculate_data method when device is away."""
    # A stamp of 0 is only stale once the host has been up longer than
    # DISTANCE_TIMEOUT. Pin the clock so this passes on a fresh CI runner too.
    monkeypatch.setattr("custom_components.bermuda.bermuda_advert.monotonic_time_coarse", lambda: 5_000.0)

    bermuda_advert.rssi_distance = 4.2
    bermuda_advert.hist_distance_by_interval = [4.2]
    bermuda_advert.stamp = 50.0
    bermuda_advert.new_stamp = None
    bermuda_advert.calculate_data()
    assert bermuda_advert.rssi_distance is None
    assert bermuda_advert.hist_distance_by_interval == []


def test_to_dict(bermuda_advert):
    """Test to_dict method."""
    advert_dict = bermuda_advert.to_dict()
    assert isinstance(advert_dict, dict)
    assert advert_dict["device_address"] == "aa:bb:cc:dd:ee:ff"
    assert advert_dict["scanner_address"] == "11:22:33:44:55:66"
    assert advert_dict["name"] == "Mock Scanner"
    assert advert_dict["area_id"] == "server_room"
    assert advert_dict["area_name"] == "server room"


def test_to_dict_only_discovers_dumpable_properties(bermuda_advert, monkeypatch):
    """Only properties explicitly marked dumpable change the dump."""
    monkeypatch.setattr(type(bermuda_advert), "plain_property", property(lambda self: "plain"), raising=False)
    monkeypatch.setattr(
        type(bermuda_advert), "extra_dump_field", dumpable_property(lambda self: "extra value"), raising=False
    )
    advert_dict = bermuda_advert.to_dict()
    assert "plain_property" not in advert_dict
    assert advert_dict["extra_dump_field"] == "extra value"


def test_repr(bermuda_advert):
    """Test __repr__ method."""
    repr_str = repr(bermuda_advert)
    assert repr_str == "aa:bb:cc:dd:ee:ff__Mock Scanner"


@pytest.mark.parametrize("bad_rssi", [127, 126, 21, -128, float("nan"), float("inf"), float("-inf")])
def test_update_advertisement_ignores_invalid_rssi(
    bermuda_advert, mock_advertisement_data, mock_scanner_device, bad_rssi, caplog
):
    """RSSI outside -127..+20 (127 is "not available", eg Android) must not enter history, and is debug-logged."""
    mock_scanner_device.async_as_scanner_get_stamp.return_value = 200.0
    mock_advertisement_data.rssi = bad_rssi
    with caplog.at_level(logging.DEBUG, logger="custom_components.bermuda"):
        bermuda_advert.update_advertisement(mock_advertisement_data, mock_scanner_device)
    assert bermuda_advert.rssi == -70
    assert len(bermuda_advert.hist_rssi) == 0 or bermuda_advert.hist_rssi[0] == -70
    assert bermuda_advert.stamp == 123.45
    assert "Ignoring invalid rssi" in caplog.text


@pytest.mark.parametrize("good_rssi", [-127, -60, 0, 20])
def test_update_advertisement_keeps_valid_rssi(bermuda_advert, mock_advertisement_data, mock_scanner_device, good_rssi):
    """Every RSSI in the BLE range -127..+20 is accepted, including 0 and positive values."""
    mock_scanner_device.async_as_scanner_get_stamp.return_value = 200.0
    mock_advertisement_data.rssi = good_rssi
    bermuda_advert.update_advertisement(mock_advertisement_data, mock_scanner_device)
    assert bermuda_advert.rssi == good_rssi
    assert bermuda_advert.hist_rssi[0] == good_rssi


def test_first_advert_with_invalid_rssi_is_ignored_safely(
    mock_parent_device, mock_advertisement_data, mock_scanner_device
):
    """A bad first reading leaves no rssi, and a later ref_power change must not crash."""
    mock_advertisement_data.rssi = 127
    ba = BermudaAdvert(
        parent_device=mock_parent_device,
        advertisementdata=mock_advertisement_data,
        options={"CONF_REF_POWER": -59, "CONF_ATTENUATION": 2.0},
        scanner_device=mock_scanner_device,
    )
    assert ba.rssi is None
    assert ba.hist_rssi == []
    assert ba.set_ref_power(-65) is None
