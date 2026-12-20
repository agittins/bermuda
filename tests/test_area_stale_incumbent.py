"""Tests for stale incumbents during Area selection.

A challenger cannot win the Area with an advert older than AREA_MAX_AD_AGE. These tests cover the
other side: an incumbent whose advert is that old must not keep the Area against a fresh, valid
challenger, but is still kept (until DISTANCE_TIMEOUT clears its distance) when nobody fresh hears
the device.
"""

from __future__ import annotations

from types import SimpleNamespace

from bluetooth_data_tools import monotonic_time_coarse

from custom_components.bermuda.const import AREA_MAX_AD_AGE, CONF_MAX_RADIUS
from custom_components.bermuda.coordinator import BermudaDataUpdateCoordinator

STALE = AREA_MAX_AD_AGE + 1


def _advert(name, area_id, distance, age=0.0):
    """Build a minimal stand-in for a BermudaAdvert last heard ``age`` seconds ago.

    ``hist_distance_by_interval`` is kept shorter than the historical-test threshold so the
    decision rests on the distance/percentage tests alone.
    """
    now = monotonic_time_coarse()
    return SimpleNamespace(
        name=name,
        area_id=area_id,
        area_name=area_id,
        rssi_distance=distance,
        stamp=now - age,
        hist_distance_by_interval=[distance, distance],
        scanner_device=SimpleNamespace(max_radius=0, last_seen=now - age),
    )


def _device(adverts, incumbent):
    """A device carrying the given adverts, with ``incumbent`` holding the Area."""
    selected = []
    return (
        SimpleNamespace(
            name="test device",
            adverts=adverts,
            area_advert=incumbent,
            diag_area_switch=None,
            apply_scanner_selection=selected.append,
        ),
        selected,
    )


def _coordinator(global_max_radius=20.0):
    return SimpleNamespace(
        options={CONF_MAX_RADIUS: global_max_radius},
        AreaTests=BermudaDataUpdateCoordinator.AreaTests,
    )


def test_fresh_challenger_replaces_stale_incumbent():
    """A scanner that stopped hearing the device cannot hold the Area against one that hears it now.

    The stale incumbent's distance is the shorter one: a smoothed distance that is no longer
    being updated, which used to block every challenger until DISTANCE_TIMEOUT.
    """
    incumbent = _advert("incumbent", "area_old", distance=1.0, age=STALE)
    challenger = _advert("challenger", "area_new", distance=3.0)
    device, selected = _device({"old": incumbent, "new": challenger}, incumbent)

    BermudaDataUpdateCoordinator._refresh_area_by_min_distance(_coordinator(), device)

    assert selected == [challenger]


def test_stale_incumbent_kept_when_no_one_fresh_hears_the_device():
    """With no fresh challenger the incumbent stays, as before (the distance timeout releases it)."""
    incumbent = _advert("incumbent", "area_old", distance=1.0, age=STALE)
    device, selected = _device({"old": incumbent}, incumbent)

    BermudaDataUpdateCoordinator._refresh_area_by_min_distance(_coordinator(), device)

    assert selected == [incumbent]


def test_stale_challenger_cannot_replace_stale_incumbent():
    """Two stale adverts: the challenger is still barred, so the incumbent stays."""
    incumbent = _advert("incumbent", "area_old", distance=3.0, age=STALE)
    challenger = _advert("challenger", "area_new", distance=1.0, age=STALE)
    device, selected = _device({"old": incumbent, "new": challenger}, incumbent)

    BermudaDataUpdateCoordinator._refresh_area_by_min_distance(_coordinator(), device)

    assert selected == [incumbent]


def test_fresh_incumbent_still_has_to_be_beaten():
    """A fresh incumbent keeps the Area against a farther challenger (unchanged behaviour)."""
    incumbent = _advert("incumbent", "area_old", distance=1.0, age=AREA_MAX_AD_AGE - 1)
    challenger = _advert("challenger", "area_new", distance=3.0)
    device, selected = _device({"old": incumbent, "new": challenger}, incumbent)

    BermudaDataUpdateCoordinator._refresh_area_by_min_distance(_coordinator(), device)

    assert selected == [incumbent]
