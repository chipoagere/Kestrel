import pytest
import yaml

from kestrel_core import config as c


def test_defaults_are_valid():
    assert c.validate(c.Config()) == []


@pytest.mark.parametrize("name,value", [
    ("standoff_m", 9.9),             # safety floor is 10 m
    ("min_investigate_alt_m", 4),
    ("patrol_altitude_m", 121),
    ("battery_return_pct", 10),
    ("scan_speed_dps", 0),
])
def test_unsafe_numbers_rejected(name, value):
    cfg = c.Config()
    setattr(cfg, name, value)
    problems = c.validate(cfg)
    assert any(name in p for p in problems)


def test_non_number_rejected():
    cfg = c.Config(standoff_m="fifteen")
    assert any("standoff_m must be a number" in p for p in c.validate(cfg))


def test_self_crossing_perimeter_rejected():
    cfg = c.Config(perimeter=[(0, 0), (30, 30), (30, 0), (0, 30)])
    assert any("crosses itself" in p for p in c.validate(cfg))


def test_too_few_points_rejected():
    cfg = c.Config(perimeter=[(0, 0), (30, 0)])
    assert any("at least 3" in p for p in c.validate(cfg))


def test_home_far_outside_fence_rejected():
    cfg = c.Config(perimeter=[(100, 100), (150, 100), (150, 150)], geofence_margin_m=10)
    assert any("home (0, 0)" in p for p in c.validate(cfg))


@pytest.mark.parametrize("text", ["6-18", "25:00-18:00", "06:00-06:00", ""])
def test_bad_hours_rejected(text):
    assert c.check_hours("working_hours", text)


def test_within_hours_day_and_overnight():
    assert c.within_hours("06:00-18:00", 12 * 60)
    assert not c.within_hours("06:00-18:00", 18 * 60)   # end is exclusive
    assert c.within_hours("19:00-05:00", 23 * 60)
    assert c.within_hours("19:00-05:00", 2 * 60)
    assert not c.within_hours("19:00-05:00", 12 * 60)


def test_zone_kind_and_duplicate_names():
    sq = [(0, 0), (5, 0), (5, 5), (0, 5)]
    cfg = c.Config(zones=[c.Zone("pit", "work_area", sq),
                          c.Zone("pit", "parking", sq)])
    problems = c.validate(cfg)
    assert any("unique" in p for p in problems)
    assert any("kind must be" in p for p in problems)


def test_thresholds_must_be_ordered():
    a = c.default_assessment()
    a["thresholds"] = {"medium": 6, "high": 3}
    assert any("below 'high'" in p for p in c.validate(c.Config(assessment=a)))


def test_save_and_load_round_trip(tmp_path):
    cfg = c.Config(patrol_altitude_m=12, standoff_m=20,
                   zones=[c.Zone("crusher", "restricted", [(5, 5), (10, 5), (10, 10)])])
    path = str(tmp_path / "config.yaml")
    c.save(cfg, path)
    assert c.load(path) == cfg


def test_load_rejects_typos(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("standof_m: 5\n")
    with pytest.raises(c.ConfigError, match="unknown setting 'standof_m'"):
        c.load(str(path))


def test_load_rejects_hand_edited_unsafe_value(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"standoff_m": 3}))
    with pytest.raises(c.ConfigError, match="standoff_m"):
        c.load(str(path))


def test_missing_keys_take_defaults_and_assessment_merges(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"assessment": {"weights": {"running": 5}}}))
    cfg = c.load(str(path))
    assert cfg.patrol_altitude_m == 10
    assert cfg.assessment["weights"]["running"] == 5
    assert cfg.assessment["weights"]["loitering"] == 2   # kept from defaults


def test_save_refuses_invalid_config(tmp_path):
    with pytest.raises(c.ConfigError):
        c.save(c.Config(standoff_m=1), str(tmp_path / "x.yaml"))


def test_typo_inside_section_rejected(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"assessment": {"weights": {"runing": 5}}}))
    with pytest.raises(c.ConfigError, match="assessment.weights.runing"):
        c.load(str(path))


def test_investigate_at_low_rejected():
    assert any("investigate_at" in p for p in c.validate(c.Config(investigate_at="LOW")))


def test_camera_must_look_down():
    assert any("gimbal_pitch_deg" in p for p in c.validate(c.Config(gimbal_pitch_deg=10)))


def test_gimbal_pitch_defaults_to_45_down():
    assert c.Config().gimbal_pitch_deg == -45.0
    assert c.from_dict({}).gimbal_pitch_deg == -45.0


def test_old_patrol_pitch_key_still_loads():
    cfg = c.from_dict({"camera": {"udp_port": 5600, "hfov_deg": 114.6, "patrol_pitch_deg": -30}})
    assert cfg.gimbal_pitch_deg == -30.0
    assert "patrol_pitch_deg" not in cfg.camera


def test_section_values_round_trip(tmp_path):
    detection = c.default_detection()
    detection["model"] = "other.pt"
    cfg = c.Config(detection=detection, investigate_at="HIGH")
    path = str(tmp_path / "config.yaml")
    c.save(cfg, path)
    assert c.load(path) == cfg


def test_old_clothing_settings_still_load_but_are_dropped():
    cfg = c.from_dict({"ppe": {"model": "x.pt"}, "assessment": {"weights": {"no_ppe": 9, "has_ppe": -9, "running": 5}}})
    assert not hasattr(cfg, "ppe") and "ppe" not in c.to_dict(cfg)
    assert not [w for w in cfg.assessment["weights"] if "ppe" in w] and cfg.assessment["weights"]["running"] == 5
