"""Fix #347: `npm warn ERESOLVE overriding peer dependency` is a warning, not a peer conflict (paoloviviani/Cerea:
install finished with 1020 packages, the real failure was later). Real `npm error ERESOLVE` still classifies."""
from tools.trials.classify import classify_log

WARN = ["npm warn ERESOLVE overriding peer dependency", "npm warn While resolving: runed@0.35.1",
        "npm warn Conflicting peer dependency: @sveltejs/kit@2.70.4", "npm warn   peerOptional @sveltejs/kit@\"^2.21.0\""]


def test_npm_warn_lines_are_not_a_peer_conflict():
    lines = WARN + ["added 1020 packages, and audited 1021 packages in 3m", "--> Performing port health check..."]
    assert classify_log(lines, "start") != "npm_peer_conflict"


def test_real_error_after_warnings_still_matches():
    assert classify_log(WARN + ["npm error code ERESOLVE", "npm error ERESOLVE unable to resolve dependency tree"],
                        "install") == "npm_peer_conflict"
    assert classify_log(["Conflicting peer dependency: react@18"], "install") == "npm_peer_conflict"


def test_other_classes_still_see_warn_lines():
    lines = ["npm warn EBADENGINE Unsupported engine", "npm warn Unsupported engine"]
    assert classify_log(lines, "install") == "node_engine_mismatch"
