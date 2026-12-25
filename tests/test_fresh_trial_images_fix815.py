"""Fix #815: yan denemenin yeni indirdigi imaj, biten denemenin temizliginde silinmez (shipkeepdev/shipkeep)."""
from datetime import datetime, timedelta, timezone

from tools.trials.loop import finished_trial_images, without_fresh_images

NOW = datetime(2026, 12, 25, 18, 35, tzinfo=timezone(timedelta(hours=3)))  # 15:35 UTC
FRESH = "registry:3.1.4 2026-12-25 15:34:50.123 +0000 UTC"
OLD = "postgres:14 2026-12-25 14:10:00.123 +0000 UTC"


def test_only_settled_images_can_be_removed():
    assert without_fresh_images([FRESH, OLD], NOW) == [OLD]
    assert finished_trial_images(without_fresh_images([FRESH, OLD], NOW), set(), "DVBLab", roomy=False) == ["postgres:14"]


def test_image_is_removable_once_the_window_has_passed():
    assert without_fresh_images([FRESH], NOW + timedelta(minutes=20)) == [FRESH]


def test_cleanup_waits_while_another_trial_may_be_pulling():
    from tools.trials.loop import another_is_pulling
    assert another_is_pulling(["cezarykluczynski/stapi"], ["rr_pod_stapi", "rr_pod_stapi_postgres"])
    assert not another_is_pulling(["cezarykluczynski/stapi"], ["rr_pod_stapi", "rr_stapi_8301"])
    assert not another_is_pulling([], [])
