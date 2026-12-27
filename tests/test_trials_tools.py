"""tools/trials: orneklem, siniflandirici, dongu yardimcilari ve rapor icin birim testleri (ag/surec yok)."""
import json

from tools.trials import classify, loop, report, sample


def test_build_query_has_scope_filters():
    q = sample.build_query("fastapi", "5..50", "2025-06-01")
    assert "topic:fastapi" in q and "stars:5..50" in q and "fork:false" in q and "archived:false" in q


def test_keep_drops_lists_and_library_topics():
    assert not sample.keep({"full_name": "x/awesome-fastapi", "topics": []})
    assert not sample.keep({"full_name": "x/y", "topics": ["fastapi", "library"]})
    assert not sample.keep({"full_name": "x/y", "is_template": True})
    assert sample.keep({"full_name": "x/shop-api", "description": "a shop", "topics": ["fastapi"]})


def test_interleave_alternates_topics_and_dedupes():
    a = [{"full_name": "a/1"}, {"full_name": "a/2"}]
    b = [{"full_name": "b/1"}, {"full_name": "A/1"}]
    assert [r["full_name"] for r in sample.interleave([a, b])] == ["a/1", "b/1", "a/2"]


def test_classify_specific_before_generic():
    logs = ["npm ERR! code ERESOLVE", "npm ERR! ERESOLVE unable to resolve dependency tree"]
    assert classify.classify_log(logs, "install") == "npm_peer_conflict"


def test_classify_env_secret_and_db():
    assert classify.classify_log(["KeyError: 'OPENAI_API_KEY'"], "start") == "missing_env_or_secret"
    assert classify.classify_log(["Error: connect ECONNREFUSED 127.0.0.1:5432"], "start") == "db_unreachable"


def test_classify_missing_script_beats_generic_pnpm_error():
    logs = [" ERR_PNPM_NO_SCRIPT  Missing script: dev", 'Command "dev" not found.']
    assert classify.classify_log(logs, "start") == "missing_script"


def test_classify_version_config_and_gosum_classes():
    assert classify.classify_log(["Your Ruby version is 3.4.13, but your Gemfile specified 3.4.10"], "install") \
        == "ruby_version_mismatch"
    assert classify.classify_log(["Failed to load configuration from config.toml: NotFound"], "start") \
        == "missing_config_file"
    assert classify.classify_log(["x.go:1:2: missing go.sum entry for module providing package y"], "start") \
        == "go_sum_missing"


def test_classify_java_toolchain_and_rails_secret():
    assert classify.classify_log(["> Cannot find a Java installation on your machine matching: {languageVersion=25}"],
                                 "start") == "java_version_mismatch"
    assert classify.classify_log(["message_encryptor.rb:307: key must be 16 bytes (ArgumentError)"], "start") \
        == "missing_env_or_secret"


def test_classify_posix_only_before_generic_module_error():
    assert classify.classify_log(["ModuleNotFoundError: No module named 'fcntl'"], "start") == "posix_only"


def test_classify_listens_elsewhere():
    assert classify.classify_log(["INFO hub: Hub listening addr=127.0.0.1:8000 backend=sqlite"], "health") \
        == "listens_elsewhere"
    assert classify.classify_log(["  ➜  Local:   https://localhost:5174/"], "health") == "listens_elsewhere"


def test_classify_patterns_from_night_run():
    c = classify.classify_log
    assert c(["dial tcp 127.0.0.1:5432: connect: connection refused"], "start") == "db_unreachable"
    assert c(['level=fatal msg="config: open /rmm/api/nats-api.conf: no such file or directory"'], "start") \
        == "missing_config_file"
    assert c(["embed.go:10:12: pattern web/dist: no matching files found"], "start") == "missing_config_file"
    assert c(["run Composer with `--ignore-platform-req=ext-intl`"], "install") == "php_ext_missing"
    assert c(["Error: connect ECONNREFUSED 127.0.0.1:8153"], "health") == "companion_service_down"
    assert c(['  Unable to find libclang: "couldn\'t find any valid shared libraries'], "start") == "missing_system_lib"
    assert c(["fatal error: openssl/ssl.h: No such file or directory"], "install") == "missing_system_lib"
    srv = "[ERROR] Sunucu :8301 portunda ayakta ama isteklere HTTP 500 dönüyor: uygulama hatası"
    assert c(["ActiveRecord::PendingMigrationError", srv], "health") == "server_error_5xx"
    assert c(["Redis::CannotConnectError - Connection refused - connect(2) for 127.0.0.1:6379 (redis://x)", srv],
             "health") == "db_unreachable"
    assert c(["Error: connect ECONNREFUSED 127.0.0.1:5432"], "health") == "db_unreachable"
    assert c(["Error: Failed to validate Maven distribution SHA-256, your Maven distribution might be compromised."],
             "start") == "integrity_check_failed"
    assert c(['npm error Unsupported URL Type "workspace:": workspace:*'], "install") == "node_workspace_protocol"


def test_classify_falls_back_to_stage():
    assert classify.classify_log(["something odd"], "install") == "install_other"
    assert classify.classify_log([], None) == "unclassified"


def test_scope_verdict():
    assert loop.scope_verdict({"framework": "cli"}) == ("out_of_scope", "cli")
    assert loop.scope_verdict({"framework": "fastapi", "run_command": None, "services": []})[0] == "unknown"
    assert loop.scope_verdict({"framework": "unknown", "run_command": "x"})[0] == "unknown"
    assert loop.scope_verdict({"framework": "node", "services": [{"run_command": "npm start"}]}) == ("in_scope", "node")


def test_stage_of_and_timeouts():
    assert loop.stage_of(["cloning", "installing", "failed"], False) == "install"
    assert loop.stage_of(["installing", "running"], True) == "health"
    assert loop.stage_of(["installing", "running", "failed"], False) == "start"
    assert loop.failure_class(["nothing"], "install", True) == "install_other"  # Fix #213: ham sinif korunur
    assert loop.failure_class(["EADDRINUSE"], "start", True) == "port_in_use"


def test_stage_of_prefers_log_markers_over_missed_statuses():
    logs = ["--> Step 1: Preparing repository", "--> Step 3: Preparing", "--> Step 4: Launching application", "x"]
    assert loop.stage_of(["failed"], False, logs) == "start"
    assert loop.stage_of(["failed"], False, logs[:2]) == "install"
    assert loop.stage_of(["running"], True, logs) == "health"


def test_done_keys_counts_only_sample_records(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in [
        {"repo": "A/b", "source": "sample"}, {"repo": "c/d", "source": "rerun"}]) + "\nnot json\n", encoding="utf-8")
    assert loop.done_keys(p) == {"a/b"}
    assert loop.done_keys(tmp_path / "missing.jsonl") == set()


def test_pop_queue_fifo(tmp_path):
    q = tmp_path / "q.txt"
    q.write_text("a/b\n\nc/d\n", encoding="utf-8")
    assert loop.pop_queue(q) == "a/b"
    assert loop.pop_queue(q) == "c/d"
    assert loop.pop_queue(q) is None
    assert loop.pop_queue(tmp_path / "none.txt") is None
    q.write_bytes("\ufeffx/y\n".encode("utf-8"))  # PowerShell utf8 BOM
    assert loop.pop_queue(q) == "x/y"


def _recs():
    return [
        {"repo": "a/web", "source": "sample", "commit": "c1", "verdict": "fail", "stage": "install",
         "log_tail": ["npm ERR! ERESOLVE"], "ecosystem": "node", "framework": "node", "at": 1, "run_s": 10},
        {"repo": "b/api", "source": "sample", "commit": "c1", "verdict": "success", "ecosystem": "python",
         "framework": "fastapi", "at": 2, "run_s": 20},
        {"repo": "c/tool", "source": "sample", "commit": "c1", "verdict": "out_of_scope", "framework": "cli", "at": 3},
        {"repo": "a/web", "source": "rerun", "commit": "c2", "verdict": "success", "ecosystem": "node",
         "framework": "node", "at": 4, "run_s": 30},
    ]


def test_report_latest_vs_first_and_classes(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in _recs()), encoding="utf-8")
    recs = report.load(p)
    assert recs[0]["class"] == "npm_peer_conflict"
    s = report.summary(recs)
    assert (s["repos"], s["tried"], s["success"], s["rate"]) == (3, 2, 2, "100.0%")
    text = report.render(recs)
    assert "50.0% (1/2)" in text  # ilk deneme
    assert "| c2 | 1 | 1 | 100.0% |" in text


def test_disk_gate_removes_idle_clones_and_blocks_when_still_low(tmp_path, monkeypatch):
    ws = tmp_path / "trial-ws"
    for name in ("busyrepo", "old1", "old2"):
        (ws / name).mkdir(parents=True)
    monkeypatch.setattr(loop, "WORKSPACE", ws)
    monkeypatch.setattr(loop, "log", lambda msg: None)
    monkeypatch.setattr(loop, "free_ram_gb", lambda: 8.0)
    lp = loop.Loop.__new__(loop.Loop)
    lp.failed_clones, lp.low_since, lp.disk_low_logged, lp.last_prune = [], None, None, None
    lp._remove = lambda d: __import__("shutil").rmtree(d)
    prunes = []
    monkeypatch.setattr(loop, "prune_caches", lambda busy=False: prunes.append(2 if busy else 1))
    monkeypatch.setattr(loop, "prune_trial_images", lambda: None)
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 6.0)
    assert lp.gates({"owner/BusyRepo"}) is False
    assert sorted(d.name for d in ws.iterdir()) == ["busyrepo"]
    assert prunes == []  # kritik degilken suren deneme varsa onbellek budanmaz
    assert lp.gates(set()) is False and prunes == [1]
    assert lp.gates(set()) is False and prunes == [1]  # 20 dakikada bir
    lp.last_prune = None
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 2.0)
    assert lp.gates({"owner/BusyRepo"}) is False and prunes == [1, 2]  # kritik: suren deneme varken kisitli budama
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 50.0)
    assert lp.gates(set()) is True


def test_superclass_and_rerun_progression():
    assert classify.superclass("db_unreachable") == "insan_girdisi"
    assert classify.superclass("missing_system_lib") == "ortam"
    assert classify.superclass("missing_script") == "arac_siniri"
    recs = [
        {"repo": "a/x", "source": "sample", "commit": "c1", "verdict": "fail", "stage": "start", "class": "missing_script"},
        {"repo": "a/x", "source": "rerun", "commit": "c2", "verdict": "success"},
        {"repo": "b/y", "source": "sample", "commit": "c1", "verdict": "fail", "stage": "health", "class": "timeout_health"},
        {"repo": "b/y", "source": "rerun", "commit": "c2", "verdict": "fail", "stage": "start", "class": "server_error_5xx"},
        {"repo": "c/z", "source": "sample", "commit": "c1", "verdict": "fail", "stage": "start", "class": "x"},
    ]
    rows = {row[0]: row for row in report.rerun_rows(recs)}
    assert set(rows) == {"a/x", "b/y"}
    assert rows["a/x"][4] == "+2.0" and rows["b/y"][4] == "+0.5"
    assert "(insan_girdisi)" not in rows["a/x"][1] and "(arac_siniri)" in rows["a/x"][1]


def test_sql_server_localdb_is_db_unreachable():
    # OpenReservation (Fix #135 sonrasi): EF Core LocalDB baglanti dizesi Linux imajinda
    tail = ["Unhandled exception. System.PlatformNotSupportedException: LocalDB is not supported on this platform."]
    assert classify.classify_log(tail, "start") == "db_unreachable"


def test_port_owner_pids_parses_netstat(monkeypatch):
    from tools.trials import loop
    out = ("  Proto  Local Address  Foreign Address  State  PID\n"
           "  TCP    127.0.0.1:7199  0.0.0.0:0  LISTENING  5752\n"
           "  TCP    127.0.0.1:71990  0.0.0.0:0  LISTENING  11\n"
           "  TCP    127.0.0.1:7199  127.0.0.1:5000  ESTABLISHED  77\n")
    monkeypatch.setattr(loop.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": out})())
    assert loop.port_owner_pids(7199) == {5752}


def test_heavy_dirs_found_up_to_depth(tmp_path):
    from tools.trials import loop
    for rel in ("node_modules/a", "apps/web/node_modules", "apps/web/src", "target/debug", ".git/node_modules",
                "a/b/c/node_modules", "src"):
        (tmp_path / rel).mkdir(parents=True)
    found = {p.relative_to(tmp_path).as_posix() for p in loop.heavy_dirs(tmp_path)}
    assert found == {"node_modules", "apps/web/node_modules", "target"}


def test_stale_trial_images_only_this_session_unused_unprotected():
    from tools.trials import loop
    rows = ["maven:3-eclipse-temurin-17 2026-12-17 02:51:14.6 +0000 UTC",
            "maven:3-eclipse-temurin-21 2026-12-17 02:51:14.6 +0000 UTC",  # koruma listesi
            "mongo:8 2026-12-17 02:32:04.3 +0000 UTC",  # kullanimda
            "axllent/mailpit:latest 2026-12-13 10:00:00.0 +0000 UTC",  # oturumdan once
            "<none>:<none> 2026-12-17 03:00:00.0 +0000 UTC"]
    assert loop.stale_trial_images(rows, {"mongo:8"}) == ["maven:3-eclipse-temurin-17"]


def test_sqlite_cannot_open_is_db_unreachable():
    # Gaeuly/shorty-api (Fix #142 sonrasi)
    tail = ["! Unable to load application: Sequel::DatabaseConnectionError: SQLite3::CantOpenException: "
            "unable to open database file"]
    assert classify.classify_log(tail, "start") == "db_unreachable"


def test_prune_caches_skips_package_manager_stores_while_busy(monkeypatch):
    from tools.trials import loop
    monkeypatch.setattr(loop, "CACHE_DIRS", ())  # gercek pnpm/pip depolari silinmesin
    ran = []
    monkeypatch.setattr(loop, "log", lambda msg: None)
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 3.0)
    monkeypatch.setattr(loop.shutil, "which", lambda name: name)
    monkeypatch.setattr(loop, "run_tree_timeout", lambda cmd, timeout, **kw: ran.append(cmd[:2]) or 0)
    loop.prune_caches(busy=True)
    assert all(c[0] in loop.SAFE_WHILE_BUSY for c in ran) and len(ran) == 1
    ran.clear()
    loop.prune_caches(busy=False)
    assert len(ran) == len(loop.CACHE_PRUNE_CMDS)


def test_report_skips_harness_invalidated_records(tmp_path):
    import json as _json
    f = tmp_path / "r.jsonl"
    f.write_text("\n".join(_json.dumps(r) for r in [
        {"repo": "a/x", "commit": "c", "verdict": "fail", "harness_note": "kilit"},
        {"repo": "b/y", "commit": "c", "verdict": "success"}]), encoding="utf-8")
    assert [r["repo"] for r in report.load(f)] == ["b/y"]


def test_run_tree_timeout_kills_tree(monkeypatch):
    import sys as _sys
    from tools.trials import loop
    killed = []
    monkeypatch.setattr(loop, "kill_tree", lambda pid: killed.append(pid) or __import__("os").kill(pid, 9))
    assert loop.run_tree_timeout([_sys.executable, "-c", "pass"], 30) == 0
    assert loop.run_tree_timeout([_sys.executable, "-c", "import time; time.sleep(30)"], 0.5) is None
    assert len(killed) == 1


def test_prune_caches_removes_cache_dirs_only_when_idle(monkeypatch, tmp_path):
    from tools.trials import loop
    d = tmp_path / "store"
    (d / "v10").mkdir(parents=True)
    monkeypatch.setattr(loop, "CACHE_DIRS", (d,))
    monkeypatch.setattr(loop, "CACHE_PRUNE_CMDS", ())
    monkeypatch.setattr(loop, "free_disk_gb", lambda: 10.0)
    loop.prune_caches(busy=True)
    assert d.exists()
    loop.prune_caches(busy=False)
    assert not d.exists()


def test_cache_env_keeps_everything_under_root(tmp_path):
    from tools.trials import loop
    env = loop.cache_env(tmp_path)
    assert env["TEMP"] == env["TMP"] == str(tmp_path / "tmp")
    assert all(v.startswith(str(tmp_path)) for v in env.values())
    assert {"npm_config_cache", "npm_config_store_dir", "UV_CACHE_DIR", "NUGET_PACKAGES"} <= set(env)


def test_queue_only_skips_sample(tmp_path):
    from tools.trials import loop
    lp = loop.Loop.__new__(loop.Loop)
    lp.queue, lp.results, lp.by_name = tmp_path / "q.txt", tmp_path / "r.jsonl", {}
    lp.sample = [{"full_name": "a/b", "url": "u"}]
    lp.queue_only = True
    assert lp.next_item(set()) is None
    lp.queue.write_text("c/d\n", encoding="utf-8")
    assert lp.next_item(set())[1] == "rerun"
    lp.queue_only = False
    assert lp.next_item(set())[0]["full_name"] == "a/b"
