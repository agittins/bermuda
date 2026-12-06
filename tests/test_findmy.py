"""Tests for Find My rolling-address tags (hass-FindMy device trackers)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.const import Platform

from custom_components.bermuda.const import (
    ADDR_TYPE_FINDMY_DEVICE,
    METADEVICE_FINDMY_DEVICE,
    METADEVICE_TYPE_FINDMY_SOURCE,
)
from custom_components.bermuda.coordinator import FINDMY_SOURCE_MAX_AGE
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator as Coordinator
from custom_components.bermuda.entity import BermudaEntity
from custom_components.bermuda.util import mac_norm

MAC1 = "c1:22:33:44:55:66"
MAC2 = "d1:22:33:44:55:66"


def _state(mac, age=timedelta(0)):
    return SimpleNamespace(
        name="Bike",
        attributes={"mac_address": mac.upper(), "local_detected_at": (datetime.now(UTC) - age).isoformat()},
    )


def _coordinator(entry_types):
    """A stand-in coordinator with one hass-FindMy entry (one device tracker) per entry type."""
    entries = [SimpleNamespace(data={"type": t}, entry_id=f"entry-{i}") for i, t in enumerate(entry_types)]
    devices, states = {}, {}
    registry = {  # entity registry id -> entry, one device tracker per hass-FindMy entry
        f"reg-{e.entry_id}": SimpleNamespace(
            id=f"reg-{e.entry_id}",
            config_entry_id=e.entry_id,
            domain=Platform.DEVICE_TRACKER,
            unique_id=f"TAG-{e.entry_id}",
            entity_id=f"device_tracker.{e.entry_id.replace('-', '_')}",
            device_id=f"dev-{e.entry_id}",
        )
        for e in entries
    }

    def get_or_create(address):  # as the coordinator does: keyed by mac_norm(address)
        address = mac_norm(address)
        return devices.setdefault(
            address,
            SimpleNamespace(
                address=address,
                address_type=None,
                metadevice_type=set(),
                findmy_identifier=None,
                create_sensor=False,
                name_by_user=None,
                name_devreg=None,
                metadevice_sources=[],
                make_name=lambda: None,
            ),
        )

    return SimpleNamespace(
        _do_findmy_device_init=True,
        _findmy_trackers={},
        hass=SimpleNamespace(
            config_entries=SimpleNamespace(async_entries=lambda *args, **kwargs: entries),
            states=SimpleNamespace(get=states.get),
        ),
        er=SimpleNamespace(
            async_get=registry.get,
            entities=SimpleNamespace(
                get_entries_for_config_entry_id=lambda entry_id: [
                    r for r in registry.values() if r.config_entry_id == entry_id
                ]
            ),
        ),
        registry=registry,
        dr=SimpleNamespace(async_get=lambda device_id: SimpleNamespace(name_by_user=None, name="Bike")),
        metadevices={},
        devices=devices,
        states=states,
        _get_or_create_device=get_or_create,
        _get_device=devices.get,
    )


def _cycle(coordinator):
    """What update_metadevices runs for Find My on each cycle."""
    Coordinator.discover_findmy_metadevices(coordinator)
    Coordinator.refresh_findmy_sources(coordinator)


@pytest.mark.parametrize(
    ("entry_type", "tracked"),
    [
        ("device_rolling_derived", True),  # hass-FindMy's current name (migrated from "device_rolling")
        ("device_rolling_pre_generated", False),  # never matched locally: no address to follow
        ("device_rolling", True),  # older hass-FindMy releases
        ("device_static", False),
        ("account", False),
    ],
)
def test_discovery_entry_types(entry_type, tracked):
    coordinator = _coordinator([entry_type])
    Coordinator.discover_findmy_metadevices(coordinator)
    assert bool(coordinator.metadevices) is tracked
    assert list(coordinator._findmy_trackers.values()) == (["reg-entry-0"] if tracked else [])


def test_discovery_creates_stable_metadevice_and_consumes_flag():
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    coordinator.devices[MAC1] = SimpleNamespace(metadevice_type=set())
    _cycle(coordinator)

    metadevice = coordinator.metadevices["findmy_tag-entry-0"]
    assert metadevice.address_type == ADDR_TYPE_FINDMY_DEVICE
    assert METADEVICE_FINDMY_DEVICE in metadevice.metadevice_type
    assert metadevice.findmy_identifier == "TAG-entry-0"
    assert metadevice.create_sensor is True
    assert metadevice.metadevice_sources == [MAC1]
    assert METADEVICE_TYPE_FINDMY_SOURCE in coordinator.devices[MAC1].metadevice_type
    assert coordinator._do_findmy_device_init is False


def test_discovery_skips_when_not_flagged():
    calls = []
    coordinator = SimpleNamespace(
        _do_findmy_device_init=False,
        hass=SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda *a, **k: calls.append("called"))),
    )
    Coordinator.discover_findmy_metadevices(coordinator)
    assert calls == []


def test_rotation_is_followed_without_rediscovery():
    """The tag changes address about every 15 minutes; the device registry does not change."""
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    _cycle(coordinator)
    assert coordinator._do_findmy_device_init is False

    coordinator.states["device_tracker.entry_0"] = _state(MAC2)
    _cycle(coordinator)  # discovery is a no-op now; the refresh must still follow the new address
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC2, MAC1]

    coordinator.states["device_tracker.entry_0"] = _state(
        MAC1
    )  # an old address back: moved to the front, not duplicated
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1, MAC2]


@pytest.mark.parametrize(
    "attributes",
    [
        {
            "mac_address": MAC2,
            "local_detected_at": (datetime.now(UTC) - FINDMY_SOURCE_MAX_AGE - timedelta(minutes=1)).isoformat(),
        },
        {"mac_address": MAC2, "local_detected_at": (datetime.now(UTC) + timedelta(minutes=2)).isoformat()},
        {"mac_address": MAC2, "local_detected_at": datetime.now().isoformat()},  # no time zone
        {"mac_address": MAC2},
        {"mac_address": "not-a-mac", "local_detected_at": datetime.now(UTC).isoformat()},
        {"mac_address": None, "local_detected_at": datetime.now(UTC).isoformat()},
    ],
)
def test_refresh_ignores_untrustworthy_addresses(attributes):
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    _cycle(coordinator)
    coordinator.states["device_tracker.entry_0"] = SimpleNamespace(name="Bike", attributes=attributes)
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]


def test_update_metadevices_refreshes_every_cycle():
    coordinator = MagicMock()
    coordinator.metadevices = {}
    Coordinator.update_metadevices(coordinator)
    Coordinator.update_metadevices(coordinator)
    calls = [c[0] for c in coordinator.method_calls if "findmy" in c[0]]
    # Discovery (gated inside, by its flag) then the refresh, on every cycle.
    assert calls == ["discover_findmy_metadevices", "refresh_findmy_sources"] * 2


def test_repeated_cycles_keep_sources_stable():
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    for _ in range(3):
        _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]


def test_state_not_loaded_yet_then_followed():
    """hass-FindMy may load after Bermuda: no state yet, then the tag appears."""
    coordinator = _coordinator(["device_rolling_derived"])
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == []
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]


@pytest.mark.parametrize(
    "entity",
    [
        SimpleNamespace(domain=Platform.SENSOR, unique_id="TAG", entity_id="sensor.tag_battery", device_id="d"),
        SimpleNamespace(domain=Platform.DEVICE_TRACKER, unique_id=None, entity_id="device_tracker.tag", device_id="d"),
    ],
)
def test_discovery_skips_other_entities(entity):
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.er = SimpleNamespace(
        entities=SimpleNamespace(get_entries_for_config_entry_id=lambda entry_id: [entity])
    )
    Coordinator.discover_findmy_metadevices(coordinator)
    assert coordinator.metadevices == {}
    assert coordinator._findmy_trackers == {}


def test_rediscovery_stops_following_a_removed_tag():
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    _cycle(coordinator)
    coordinator.hass.config_entries = SimpleNamespace(async_entries=lambda *args, **kwargs: [])
    coordinator._do_findmy_device_init = True
    coordinator.states["device_tracker.entry_0"] = _state(MAC2)
    _cycle(coordinator)
    assert coordinator._findmy_trackers == {}
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]


@pytest.mark.parametrize(
    ("identifiers", "rearmed"),
    [
        ({("findmy", "TAG-ID")}, True),  # a hass-FindMy device: identifiers only, no connections
        ({("other_integration", "X")}, False),
    ],
)
def test_devreg_change_rearms_discovery_for_findmy_devices(identifiers, rearmed):
    """A tag added (or changed) in hass-FindMy after startup must be discovered."""
    device_entry = SimpleNamespace(connections=set(), identifiers=identifiers, name_by_user=None)
    coordinator = SimpleNamespace(
        devices={},
        dr=SimpleNamespace(async_get=lambda device_id: device_entry),
        _scanner_init_pending=False,
        _do_private_device_init=False,
        _do_findmy_device_init=False,
    )
    for action in ("create", "update"):
        coordinator._do_findmy_device_init = False
        event = SimpleNamespace(data={"action": action, "device_id": "tag-device", "changes": {}})
        Coordinator.handle_devreg_changes(coordinator, event)
        assert coordinator._do_findmy_device_init is rearmed


def test_findmy_metadevice_links_to_findmy_device_registry_identifier():
    """Bermuda entities congeal with the originating FindMy device."""
    entity = object.__new__(BermudaEntity)
    entity._device = SimpleNamespace(
        is_scanner=False,
        address_type=ADDR_TYPE_FINDMY_DEVICE,
        findmy_identifier="AIRTAG-ID",
        unique_id="findmy_airtag-id",
        address="findmy_airtag-id",
        name="Bike",
    )
    device_info = entity.device_info
    assert device_info["identifiers"] == {("findmy", "AIRTAG-ID")}
    assert device_info["connections"] == set()


def test_first_address_is_taken_even_if_older_than_max_age():
    """After a reload no address is known; hass-FindMy only re-stamps a still tag at a rotation."""
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1, age=FINDMY_SOURCE_MAX_AGE * 2)
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]
    coordinator.states["device_tracker.entry_0"] = _state(MAC2, age=FINDMY_SOURCE_MAX_AGE * 2)
    _cycle(coordinator)  # ...but a stale detection never replaces a known address
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC1]


def test_renamed_tracker_entity_is_still_followed():
    """Renaming the entity_id fires no device registry event; the tracker is resolved each cycle."""
    coordinator = _coordinator(["device_rolling_derived"])
    coordinator.states["device_tracker.entry_0"] = _state(MAC1)
    _cycle(coordinator)
    coordinator.registry["reg-entry-0"].entity_id = "device_tracker.renamed"
    coordinator.states.pop("device_tracker.entry_0")
    coordinator.states["device_tracker.renamed"] = _state(MAC2)
    _cycle(coordinator)
    assert coordinator.metadevices["findmy_tag-entry-0"].metadevice_sources == [MAC2, MAC1]


def test_devreg_remove_rearms_discovery():
    """We keep no device_id for the tags, so any removal re-runs discovery (as for Private BLE)."""
    coordinator = SimpleNamespace(
        get_scanners=[],
        _scanner_init_pending=False,
        _do_private_device_init=False,
        _do_findmy_device_init=False,
    )
    event = SimpleNamespace(data={"action": "remove", "device_id": "gone-device"})
    Coordinator.handle_devreg_changes(coordinator, event)
    assert coordinator._do_findmy_device_init is True
