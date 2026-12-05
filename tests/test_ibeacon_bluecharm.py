"""BlueCharm beacons switch UUID on movement, without changing their MAC.

A BC04P (and similar beacons) advertises its normal iBeacon UUID most of the
time, then switches to a second UUID for a short burst when its motion sensor
triggers.  Bermuda aggregates those adverts under the transmitting MAC before
feeding an iBeacon metadevice, so the source device's ``beacon_unique_id`` must
always end up describing the *most recently received* payload.

These tests cover the manufacturer-data history ordering bug that made the
older UUID win, which in turn caused Bermuda to sever/feed the wrong metadevice
and made the movement beacon appear stuck or never appear at all.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.bermuda.bermuda_device import BermudaDevice

# Same MAC, same major/minor - only the final UUID nibble changes on movement.
STILL_UUID = "1b6295d54f744c58a2d8cd83ca26bdf4"
MOVEMENT_UUID = "1b6295d54f744c58a2d8cd83ca26bdf5"
BEACON_MAC = "dd:34:02:0b:19:fc"


def _ibeacon_payload(uuid_hex: str) -> bytes:
    """Build a well-formed iBeacon manufacturer payload for the given UUID."""
    return b"\x02\x15" + bytes.fromhex(uuid_hex) + b"\x0e\xfe\x00\x01" + b"\xc5"  # major 3838, minor 1, power


def _device():
    coordinator = MagicMock()
    coordinator.options = {}
    coordinator.get_manufacturer_from_id.return_value = (None, False)
    return BermudaDevice(address=BEACON_MAC, coordinator=coordinator), coordinator


def _advert(payloads: list[bytes]):
    """Mimic BermudaAdvert's newest-first manufacturer_data history."""
    return SimpleNamespace(service_uuids=[], manufacturer_data=[{0x004C: payload} for payload in payloads])


def test_bluecharm_movement_uuid_is_applied_last():
    """The movement UUID must win when the beacon starts moving.

    The advert history is newest-first, so the movement payload is at index 0
    and the still payload is older.  Every entry must still be processed (the
    routine is generic), but the movement UUID must be applied last.
    """
    device, coordinator = _device()
    applied_ids: list[str] = []
    coordinator.register_ibeacon_source.side_effect = lambda _dev: applied_ids.append(_dev.beacon_unique_id)

    device.process_manufacturer_data(_advert([_ibeacon_payload(MOVEMENT_UUID), _ibeacon_payload(STILL_UUID)]))

    expected_still = f"{STILL_UUID}_3838_1"
    expected_movement = f"{MOVEMENT_UUID}_3838_1"

    # Both history entries were processed, oldest first, newest last.
    assert applied_ids == [expected_still, expected_movement]
    assert device.beacon_unique_id == expected_movement
    assert device.beacon_uuid == MOVEMENT_UUID


def test_bluecharm_still_uuid_is_applied_last_when_movement_ends():
    """The still UUID must win again once the 30-second movement burst ends."""
    device, coordinator = _device()

    # Reverting to a UUID already in the history still adds a new entry at the
    # head of the list, so the list can contain the same payload more than once.
    device.process_manufacturer_data(
        _advert(
            [
                _ibeacon_payload(STILL_UUID),
                _ibeacon_payload(MOVEMENT_UUID),
                _ibeacon_payload(STILL_UUID),
            ]
        )
    )

    assert device.beacon_unique_id == f"{STILL_UUID}_3838_1"
    assert device.beacon_uuid == STILL_UUID
