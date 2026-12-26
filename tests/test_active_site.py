"""Kestrel shares the site it is flying; Kestrel Control draws that one."""
import os

import pytest

from kestrel_core import active_site
from kestrel_core.config import Config, ConfigError, Zone

SQUARE = [(0.0, 0.0), (50.0, 0.0), (50.0, 50.0), (0.0, 50.0)]


def test_round_trip_shares_only_the_site(tmp_path):
    path = str(tmp_path / active_site.FILENAME)
    cfg = Config(perimeter=SQUARE, zones=[Zone("yard", "work_area", SQUARE)], battery_return_pct=40.0)
    cfg.camera["source"] = "rtsp://user:secret@cam/1"
    active_site.write(cfg, "sim/kestrel_sim.yaml", path)
    got = active_site.read(path)
    assert got.cfg.perimeter == SQUARE and got.cfg.zones == cfg.zones
    assert got.cfg.battery_return_pct == 40.0 and got.source == "sim/kestrel_sim.yaml"
    assert "secret" not in open(path).read()


@pytest.mark.parametrize("text", ["", "site: {}", "site: {perimeter: [[0, 0]]}", "a: [", "site: 3"])
def test_unusable_file_is_an_error_not_the_default_perimeter(tmp_path, text):
    p = tmp_path / "a.yaml"
    p.write_text(text)
    with pytest.raises(ConfigError):
        active_site.read(str(p))


def test_failure_to_share_never_stops_the_flight(tmp_path):
    import kestrel
    warnings = []

    class A:
        log_path = str(tmp_path / "missing_dir" / "intrusions.log")
        warn = staticmethod(warnings.append)
    kestrel.share_site(Config(), "config.yaml", A)
    assert len(warnings) == 1


def test_kestrel_shares_next_to_its_log(tmp_path):
    import kestrel

    class A:
        log_path = str(tmp_path / "intrusions.log")
    kestrel.share_site(Config(perimeter=SQUARE), "config.yaml", A)
    assert active_site.read(os.path.join(tmp_path, active_site.FILENAME)).cfg.perimeter == SQUARE
