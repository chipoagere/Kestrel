from kestrel_core import config as c
from kestrel_core import wizard as w


def scripted(answers):
    """Fake keyboard: returns the next answer each time a question is asked."""
    it = iter(answers)
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return next(it)
    return ask, asked


QUESTIONS_BEFORE_ZONES = 10  # altitude ... working hours


def test_enter_through_everything_gives_defaults(tmp_path):
    path = str(tmp_path / "config.yaml")
    ask, _ = scripted([""] * QUESTIONS_BEFORE_ZONES + ["n"])
    cfg = w.setup(path, ask=ask, out=lambda *_: None)
    assert cfg == c.Config()
    assert c.load(path) == cfg


def test_bad_answers_are_reasked(tmp_path):
    out = []
    answers = ["abc", "500", "15",            # altitude: not a number, too high, ok
               "1,1; 2,2",                    # perimeter: too few points
               "",                            # perimeter: default
               "", "", "",                    # margin, battery, scan
               "5", "12",                     # standoff: below 10 m floor, then ok
               "", "", "",                    # min alt, observe, lost
               "6-18", "07:00-17:00",         # hours: bad format, then ok
               "y", "Pit", "2", "5,5; 10,5; 10,10",   # one restricted zone
               "n"]
    ask, _ = scripted(answers)
    cfg = w.setup(str(tmp_path / "c.yaml"), ask=ask, out=out.append)
    assert cfg.patrol_altitude_m == 15
    assert cfg.standoff_m == 12
    assert cfg.working_hours == "07:00-17:00"
    assert cfg.zones == [c.Zone("Pit", "restricted", [(5, 5), (10, 5), (10, 10)])]
    text = "\n".join(out)
    assert "isn't a number" in text
    assert "standoff_m must be between" in text


def test_reuse_saved_config(tmp_path):
    path = str(tmp_path / "config.yaml")
    c.save(c.Config(patrol_altitude_m=20), path)
    ask, asked = scripted(["u"])
    cfg = w.setup(path, ask=ask, out=lambda *_: None)
    assert cfg.patrol_altitude_m == 20
    assert len(asked) == 1


def test_edit_uses_saved_values_as_defaults(tmp_path):
    path = str(tmp_path / "config.yaml")
    c.save(c.Config(patrol_altitude_m=20), path)
    ask, asked = scripted(["e"] + [""] * QUESTIONS_BEFORE_ZONES + ["n"])
    cfg = w.setup(path, ask=ask, out=lambda *_: None)
    assert cfg.patrol_altitude_m == 20
    assert "[20]" in asked[1]


def test_combined_problem_sends_user_round_again(tmp_path):
    # A perimeter far from home is fine on its own but puts take-off outside
    # the geofence; that's only caught when the whole config is checked.
    far = "100,100; 150,100; 150,150"
    first = ["", far] + [""] * 8 + ["n"]
    second = ["", "30,0; 40,25; 15,45; 0,0"] + [""] * 8 + ["n"]
    out = []
    ask, _ = scripted(first + second)
    cfg = w.setup(str(tmp_path / "c.yaml"), ask=ask, out=out.append)
    assert cfg.perimeter[-1] == (0, 0)
    assert any("home (0, 0)" in line for line in out)


def test_broken_saved_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("standoff_m: 2\n")
    out = []
    ask, _ = scripted([""] * QUESTIONS_BEFORE_ZONES + ["n"])
    cfg = w.setup(str(path), ask=ask, out=out.append)
    assert cfg.standoff_m == 15
    assert any("can't be used" in line for line in out)


def test_parse_points():
    assert w.parse_points("30,0; 40, 25 ;15,45;") == [(30, 0), (40, 25), (15, 45)]
