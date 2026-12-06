"""A redacted dump must not show a Find My tag's hass-FindMy identifier.

The identifier stays the same while the tag's address rotates, so a shared dump
that shows it can link the tag across rotations.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Context, ServiceCall
from homeassistant.util import slugify

from custom_components.bermuda.const import ADDR_TYPE_FINDMY_DEVICE, BDADDR_TYPE_OTHER, CONF_DEVICES
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator as Coordinator
from custom_components.bermuda.bermuda_device import BermudaDevice
from custom_components.bermuda.util import mac_norm

# Made-up identifiers in the shape of an accessory UUID, mixed case.
TAG_ID = "0A1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D"
CFG_TAG_ID = "F0E1D2C3-B4A5-4968-8776-5A4B3C2D1E0F"
SCANNER = "aa:bb:cc:dd:ee:01"
SOURCE = "c1:22:33:44:55:66"  # the tag's current rolling address


def _device(address, address_type, findmy_identifier=None):
    def to_dict():
        return {
            "address": address,
            "name": f"bermuda_{slugify(address)}",
            "address_type": address_type,
            "findmy_identifier": findmy_identifier,
            "metadevice_sources": [SOURCE] if findmy_identifier else [],
            "area_advert": f"Bike [{address}]",
            "adverts": {f"{address}__{SCANNER}": {"device_address": address}},
        }

    return SimpleNamespace(address=address, address_type=address_type, to_dict=to_dict)


def _coordinator(configured=()):
    coordinator = Coordinator.__new__(Coordinator)
    coordinator.redactions = {}
    coordinator.stamp_redactions_expiry = None
    coordinator._redact_generic_re = re.compile(
        r"(?P<start>[0-9A-Fa-f]{2})[:_-]([0-9A-Fa-f]{2}[:_-]){4}(?P<end>[0-9A-Fa-f]{2})"
    )
    coordinator._redact_generic_sub = r"\g<start>:xx:xx:xx:xx:\g<end>"
    coordinator._scanner_list = {SCANNER}
    coordinator.pb_state_sources = []
    # The config flow stores the selected address upper-cased.
    coordinator.options = {CONF_DEVICES: [address.upper() for address in configured]}
    coordinator.hass = SimpleNamespace()
    coordinator.devices = {}
    for identifier in (TAG_ID, CFG_TAG_ID):
        address = mac_norm(f"findmy_{identifier}")
        coordinator.devices[address] = _device(address, ADDR_TYPE_FINDMY_DEVICE, identifier)
    coordinator.devices[SOURCE] = _device(SOURCE, BDADDR_TYPE_OTHER)
    coordinator.devices[SCANNER] = _device(SCANNER, BDADDR_TYPE_OTHER)
    return coordinator


async def _redacted_dump(coordinator):
    call = ServiceCall(coordinator.hass, "bermuda", "dump_devices", {"redact": True}, Context(user_id=None))
    return json.dumps(await Coordinator.service_dump_devices(coordinator, call)).lower()


def _leaks(blob, identifier):
    """Any piece of the identifier that would still single the tag out."""
    identifier = identifier.lower()
    return [piece for piece in (identifier, *identifier.split("-")) if piece in blob]


@pytest.mark.asyncio
@pytest.mark.parametrize("configured", [(), (f"findmy_{CFG_TAG_ID}",)], ids=["discovered", "configured"])
async def test_redacted_dump_hides_findmy_identifiers(configured):
    blob = await _redacted_dump(_coordinator(configured))
    assert _leaks(blob, TAG_ID) == []
    assert _leaks(blob, CFG_TAG_ID) == []
    # The tags are still told apart, and other addresses are still redacted.
    assert "findmy_" in blob
    assert SCANNER not in blob
    assert SOURCE not in blob


@pytest.mark.asyncio
async def test_unredacted_dump_still_shows_the_identifier():
    coordinator = _coordinator()
    call = ServiceCall(coordinator.hass, "bermuda", "dump_devices", {}, Context(user_id=None))
    blob = json.dumps(await Coordinator.service_dump_devices(coordinator, call)).lower()
    assert TAG_ID.lower() in blob


def test_a_tag_keeps_one_number_wherever_it_appears():
    coordinator = _coordinator()
    address = mac_norm(f"findmy_{TAG_ID}")
    alone = coordinator.redact_data(address)
    in_text = coordinator.redact_data(f"Bike [{address}]")
    number = re.search(r"FINDMY_(\d+)", alone).group(1)
    assert re.findall(r"FINDMY_(\d+)", in_text) == [number]
    assert _leaks(in_text, TAG_ID) == []


def test_bare_identifier_inside_other_text_is_redacted():
    redacted = _coordinator().redact_data(f"tracker {TAG_ID} last seen")
    assert TAG_ID.lower() not in redacted.lower()


def test_short_identifier_is_redacted_only_as_part_of_the_address():
    """Known limit: a bare identifier under 8 characters is not listed, as it
    would be replaced wherever it occurs."""
    coordinator = _coordinator()
    address = mac_norm("findmy_abc123")
    coordinator.devices[address] = _device(address, ADDR_TYPE_FINDMY_DEVICE, "abc123")
    assert "abc123" not in coordinator.redact_data(address)
    assert coordinator.redact_data("abc123") == "abc123"


def test_default_name_of_an_unnamed_tag_is_redacted():
    """A tag nothing has named (e.g. still configured after hass-FindMy is gone)
    keeps Bermuda's default name, which holds the identifier slugified."""
    coordinator = _coordinator()
    address = mac_norm(f"findmy_{TAG_ID}")
    device = BermudaDevice(address, MagicMock(options={}, hass_version_min_2025_4=True))
    assert TAG_ID.lower().replace("-", "_") in device.name
    redacted = coordinator.redact_data(device.name).lower()
    assert _leaks(redacted, TAG_ID) == []
    assert _leaks(redacted.replace("_", "-"), TAG_ID) == []


def test_slugified_identifier_on_its_own_is_redacted():
    redacted = _coordinator().redact_data(slugify(TAG_ID))
    assert _leaks(redacted.replace("_", "-"), TAG_ID) == []


def test_default_name_with_a_short_identifier_is_redacted():
    """The bare short identifier stays visible (see above), but the name, which
    holds the slugified address, does not."""
    coordinator = _coordinator()
    address = mac_norm("findmy_ab-123")
    coordinator.devices[address] = _device(address, ADDR_TYPE_FINDMY_DEVICE, "ab-123")
    device = BermudaDevice(address, MagicMock(options={}, hass_version_min_2025_4=True))
    assert "ab_123" in device.name
    assert "ab_123" not in coordinator.redact_data(device.name)
