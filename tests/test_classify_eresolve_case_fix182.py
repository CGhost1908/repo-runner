"""Fix #182: ERESOLVE eslesmesi buyuk/kucuk harfe duyarli; `packageResolve`/`Resolver.resolveReference` yanlis pozitif vermez."""
from tools.trials.classify import classify_log


def test_real_eresolve_is_peer_conflict():
    assert classify_log(["npm error code ERESOLVE", "npm error ERESOLVE unable to resolve dependency tree"], "install") == "npm_peer_conflict"


def test_conflicting_peer_dependency_still_matches():
    assert classify_log(["Conflicting peer dependency: react@18"], "install") == "npm_peer_conflict"


def test_stack_frames_are_not_peer_conflict():
    lines = ["    at packageResolve (node:internal/modules/esm/resolve:768:81)",
             "    at BeanDefinitionValueResolver.resolveReference(BeanDefinitionValueResolver.java:356)"]
    assert classify_log(lines, "start") != "npm_peer_conflict"
