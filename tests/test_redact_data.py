"""Tests for redact_data, which washes addresses out of diagnostics and dumps."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from custom_components.bermuda.const import ADDR_TYPE_PRIVATE_BLE_DEVICE
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator
from custom_components.bermuda.util import mac_explode_formats

IBEACON_UUID = "0123456789abcdef0123456789abcdef"
IBEACON = f"{IBEACON_UUID}_100_2"
IRK = "fedcba9876543210fedcba9876543210"


class CountingDict(dict):
    """A dict that counts how often all of it is read."""

    reads = 0

    def items(self):
        """Count, then read."""
        self.reads += 1
        return super().items()

    def __iter__(self):
        self.reads += 1
        return super().__iter__()


def redactions():
    """A redaction list as redaction_list_update builds it."""
    out = CountingDict()
    for mac, fix in (("aa:bb:cc:dd:ee:01", "aa::SCANNER_1::01"), ("aa:bb:cc:dd:ee:02", "aa::CFG_MAC_2::02")):
        for altmac in mac_explode_formats(mac):
            out[altmac] = fix
    out[IBEACON] = "0123::OTHER_iBea_3::_100_2"
    out[IBEACON_UUID] = "0123::OTHER_iBea_3__100_2::"
    out[IRK] = "fedc::IRK_DEV_4"
    return out


@pytest.fixture
def coordinator():
    """Just enough of a coordinator."""
    this = SimpleNamespace(
        redactions=redactions(),
        _redact_generic_re=re.compile(r"(?P<start>[0-9A-Fa-f]{2})[:_-]([0-9A-Fa-f]{2}[:_-]){4}(?P<end>[0-9A-Fa-f]{2})"),
        _redact_generic_sub=r"\g<start>:xx:xx:xx:xx:\g<end>",
        redaction_list_update=lambda: None,
    )
    this.redact = lambda data: BermudaDataUpdateCoordinator.redact_data(this, data)
    return this


@pytest.mark.parametrize("separator", [":", "", "-", "_", "."])
@pytest.mark.parametrize("case", [str.lower, str.upper])
def test_every_format_of_an_address(coordinator, separator, case):
    """An address is found alone and within other text, however it is written."""
    mac = case("aa:bb:cc:dd:ee:01".replace(":", separator))
    assert coordinator.redact(mac) == "aa::SCANNER_1::01"
    assert coordinator.redact(f"room [{mac}]") == "room [aa::SCANNER_1::01]"


def test_every_address_in_one_string(coordinator):
    """The key of an advert holds two addresses, and neither may be left in it."""
    out = coordinator.redact("AA:BB:CC:DD:EE:01__aabbccddee02 aa-bb-cc-dd-ee-01 11:22:33:44:55:66")
    assert out == "aa::SCANNER_1::01__aa::CFG_MAC_2::02 aa::SCANNER_1::01 11:xx:xx:xx:xx:66"


def test_addresses_next_to_each_other(coordinator):
    """No separator is needed between two addresses, or around one."""
    assert coordinator.redact("aabbccddee01aabbccddee02") == "aa::SCANNER_1::01aa::CFG_MAC_2::02"
    assert coordinator.redact("4c00aabbccddee01ff") == "4c00aa::SCANNER_1::01ff"


def test_the_longest_match_wins(coordinator):
    """An iBeacon's uuid is also the start of its full address."""
    assert coordinator.redact(f"x {IBEACON} y") == "x 0123::OTHER_iBea_3::_100_2 y"
    assert coordinator.redact(f"4c000215{IBEACON_UUID}00640002") == "4c0002150123::OTHER_iBea_3__100_2::00640002"


def test_the_longest_match_wins_wherever_it_starts(coordinator):
    """A shorter one that overlaps the start of it must not keep it from being found."""
    coordinator.redactions["1234fedcba"] = "SHORT"
    assert coordinator.redact(f"1234{IRK}") == "1234fedc::IRK_DEV_4"
    assert coordinator.redact(f"1234fedcba {IRK} 1234fedcba") == "SHORT fedc::IRK_DEV_4 SHORT"


def test_many_matches_in_one_string(coordinator):
    """Their number is not limited by the recursion limit."""
    assert coordinator.redact("aabbccddee01" * 5000) == "aa::SCANNER_1::01" * 5000


def test_an_irk(coordinator):
    """Redactions need not look like a MAC address."""
    assert coordinator.redact(IRK) == "fedc::IRK_DEV_4"
    assert coordinator.redact(f"irk {IRK.upper()}!") == "irk fedc::IRK_DEV_4!"


@pytest.mark.parametrize("text", ["", "Kitchen", "Nick's Watch", "aa:bb:cc:dd:ee", "aabbccddee0"])
def test_other_text_is_left_alone(coordinator, text):
    """Including its case, and parts of an address."""
    assert coordinator.redact(text) == text


def test_an_empty_redaction_is_ignored(coordinator):
    """It would match everywhere."""
    coordinator.redactions[""] = "never"
    assert coordinator.redact("Kitchen aa:bb:cc:dd:ee:01") == "kitchen aa::SCANNER_1::01"
    assert coordinator.redact("") == ""


def test_structure(coordinator):
    """Keys and values are redacted at any depth, other types are passed through, and the input is not changed."""
    data = {"aa:bb:cc:dd:ee:01": [{"a": "AABBCCDDEE02", 7: None}, 1.5, True, ["Kitchen"]]}
    assert coordinator.redact(data) == {
        "aa::SCANNER_1::01": [{"a": "aa::CFG_MAC_2::02", 7: None}, 1.5, True, ["Kitchen"]]
    }
    assert data == {"aa:bb:cc:dd:ee:01": [{"a": "AABBCCDDEE02", 7: None}, 1.5, True, ["Kitchen"]]}


def test_a_repeated_string_is_redacted_once(coordinator):
    """Most strings in a dump are the names of attributes, many thousands of times over."""
    calls = []
    generic = coordinator._redact_generic_re
    coordinator._redact_generic_re = SimpleNamespace(sub=lambda fix, text: calls.append(text) or generic.sub(fix, text))
    coordinator.redact([{"rssi": "Kitchen"}] * 50)
    assert sorted(calls) == ["Kitchen", "rssi"]
    coordinator.redact("Kitchen")  # the cache must not outlive a call: the redactions change.
    assert len(calls) == 3


def test_with_the_real_redaction_list(coordinator):
    """The list that redaction_list_update builds is the one that gets used."""
    random_mac, scanner, configured = "c1:22:33:44:55:66", "aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"
    coordinator.redactions = {}
    coordinator.scanner_list = [scanner]
    coordinator.options = {"configured_devices": [configured]}
    coordinator.devices = {
        random_mac: SimpleNamespace(address_type="random"),
        IRK: SimpleNamespace(address_type=ADDR_TYPE_PRIVATE_BLE_DEVICE),
        IBEACON: SimpleNamespace(address_type="iBeacon"),
    }
    coordinator.redaction_list_update = lambda: BermudaDataUpdateCoordinator.redaction_list_update(coordinator)
    out = coordinator.redact(
        f"{scanner.upper()} {configured.replace(':', '')} {random_mac} {IRK} {IBEACON} 4c000215{IBEACON_UUID}"
    )
    for secret in (scanner, configured.replace(":", ""), random_mac, IRK, IBEACON, IBEACON_UUID):
        assert secret not in out.lower()
    for named in ("SCANNER_", "CFG_MAC_", "OTHER_MAC_", "IRK_DEV_", "OTHER_iBea_"):
        assert named in out


def test_the_list_is_refreshed_once_and_not_read_per_string(coordinator):
    """
    The cost must not be strings times redactions.

    That blocked the event loop for minutes on an install with 1,000 devices.
    """
    updates = []
    coordinator.redaction_list_update = lambda: updates.append(1)
    coordinator.redact([f"string {n} aa:bb:cc:dd:ee:01" for n in range(200)])
    assert updates == [1]
    assert coordinator.redactions.reads <= 2
