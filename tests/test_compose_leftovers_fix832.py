"""Fix #832: denemenin kendi actigi compose kapsayicilari kaldirilir, baskasininkine dokunulmaz (shipkeepdev/shipkeep)."""
from tools.trials.loop import compose_leftovers


def test_only_containers_started_from_the_trial_folder(tmp_path):
    ws = tmp_path / "trial-ws" / "shipkeep"
    rows = [f"a1\t{ws}", f"a2\t{ws / 'deploy'}", f"b1\t{tmp_path / 'trial-ws' / 'shipkeep2'}", "c1\t", f"d1\t{tmp_path}"]
    assert compose_leftovers(rows, ws) == ["a1", "a2"]
