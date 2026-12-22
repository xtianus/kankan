from types import SimpleNamespace

import pytest

from tests import suite_speed


@pytest.mark.parametrize("count, slow, workers", [(4020, 11, 16), (100, 40, 16), (5, 2, 16), (7, 7, 2), (0, 0, 4)])
def test_spread_slow_keeps_every_test_once(count, slow, workers):
    items = list(range(count))
    ordered = suite_speed.spread_slow(items, lambda item: item >= count - slow, workers)
    assert sorted(ordered) == items


def test_spread_slow_starts_each_share_with_a_slow_test():
    ordered = suite_speed.spread_slow(list(range(40)), lambda item: item in (7, 8, 9, 39), 4)
    assert [ordered[start] for start in (0, 10, 20, 30)] == [7, 8, 9, 39]
    rest = [item for item in ordered if item not in (7, 8, 9, 39)]
    assert rest == sorted(rest)  # the other tests keep their order


def test_ram_temproot_needs_room_in_the_directory_and_in_memory(tmp_path, monkeypatch):
    free = [suite_speed.RAM_DIR_FREE]
    monkeypatch.setattr(suite_speed.shutil, "disk_usage", lambda path: SimpleNamespace(free=free[0]))
    enough = suite_speed.MEMORY_AVAILABLE
    assert suite_speed.ram_temproot(tmp_path, enough) == tmp_path
    assert suite_speed.ram_temproot(tmp_path, enough - 1) is None
    free[0] -= 1
    assert suite_speed.ram_temproot(tmp_path, enough) is None


def test_ram_temproot_without_the_directory(tmp_path):
    assert suite_speed.ram_temproot(tmp_path / "absent", suite_speed.MEMORY_AVAILABLE) is None


def test_available_memory(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:  9 kB\nMemAvailable:    7 kB\n")
    assert suite_speed.available_memory(meminfo) == 7 * 1024
    assert suite_speed.available_memory(tmp_path / "absent") == 0
