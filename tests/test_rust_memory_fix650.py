"""Fix #650: derleme surerken 137 ile olen Rust yapisi tek isle surer (rust-ui/ui e7d2f80)."""
import pytest

from backend.services import rust_build_retry as rb

RUN = 'docker run --rm --name rr_ui_8301 -p 8301:8301 -e PORT=8301 -e CARGO_BUILD_JOBS=2 -v "C:/ws/ui:/app" -w /app rust:1 sh -c "dx build --web"'
# gunlugun son satirlari (aynen)
KILLED = ["$ " + RUN, "503.47s  INFO Compiled [223/523]: aws_lc_rs", "509.28s  INFO Compiled [268/559]: dioxus_fullstack_core",
          "[ERROR] Application process exited unexpectedly (Exit code: 137).",
          "[HINT] Ortamsal (bellek): süreç belleği tükendiği için durdu (exit 137). Diğer uygulamaları kapatıp yeniden deneyin."]


def _svc():
    return {"framework": "rust_docker", "install_command": None, "run_command": RUN, "port": 8301, "working_dir": "."}


def test_kill_during_the_build_continues_with_one_job(tmp_path):
    run = {}
    out, note = rb.plan_retry(run, KILLED, _svc(), tmp_path)
    assert out["run_command"] == RUN.replace("JOBS=2", "JOBS=1") and "#650" in note
    assert rb.plan_retry(run, KILLED, _svc(), tmp_path) is None


def test_plain_cargo_output_counts_too(tmp_path):
    lines = [KILLED[0], "   Compiling sqlx-core v0.8.6", *KILLED[3:]]
    assert rb.plan_retry({}, lines, _svc(), tmp_path) is not None


@pytest.mark.parametrize("lines", [
    [KILLED[0], "   Compiling app v0.1.0 (/app)", "    Finished `dev` profile [unoptimized] target(s) in 9m 08s",
     "     Running `target/debug/app`", *KILLED[3:]],  # uygulama acildiktan sonra oldu
    [*KILLED[:3], KILLED[3].replace("137", "1")],
    [KILLED[0], *KILLED[3:]],
], ids=["calisirken", "baska-cikis", "derleme-yok"])
def test_other_exits_are_not_this_rule(tmp_path, lines):
    assert rb.plan_retry({}, lines, _svc(), tmp_path) is None
