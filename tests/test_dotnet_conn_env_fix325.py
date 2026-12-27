"""Fix #325: when a sidecar's host port moved, a native .NET app's appsettings ConnectionStrings get an env override
(EdiWang/Moonglade: Host=localhost;Port=5432 while the pod published :64907). Offline: tmp_path files only."""
import json

from backend.services import sidecars


def _write(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


def test_postgres_port_rewritten_and_file_untouched(tmp_path):
    cs = "Host=localhost;Port=5432;Database=app;Username=u;Password=p"
    _write(tmp_path, "src/Web/appsettings.json", {"ConnectionStrings": {"Main": cs}})
    env = sidecars.dotnet_connection_env(tmp_path, {5432: 64907})
    assert env == {"ConnectionStrings__Main": "Host=localhost;Port=64907;Database=app;Username=u;Password=p"}
    assert json.loads((tmp_path / "src/Web/appsettings.json").read_text())["ConnectionStrings"]["Main"] == cs


def test_sqlserver_comma_form_and_default_npgsql_port(tmp_path):
    _write(tmp_path, "appsettings.Development.json", {"ConnectionStrings": {
        "Sql": "Server=tcp:localhost,1433;Database=x;User Id=sa", "Pg": "Host=127.0.0.1;Database=x"}})
    env = sidecars.dotnet_connection_env(tmp_path, {1433: 50001, 5432: 50002})
    assert env["ConnectionStrings__Sql"] == "Server=tcp:localhost,50001;Database=x;User Id=sa"
    assert env["ConnectionStrings__Pg"] == "Host=127.0.0.1;Database=x;Port=50002"


def test_unmoved_remote_or_missing_stay_untouched(tmp_path):
    _write(tmp_path, "appsettings.json", {"ConnectionStrings": {
        "Remote": "Host=db.example.com;Port=5432", "Other": "Host=localhost;Port=3306", "Lite": "Data Source=a.db"}})
    assert sidecars.dotnet_connection_env(tmp_path, {5432: 50002}) == {}
    assert sidecars.dotnet_connection_env(tmp_path, {}) == {}
    assert sidecars.dotnet_connection_env(tmp_path / "missing", {5432: 1}) == {}


def test_bin_obj_and_deep_dirs_skipped(tmp_path):
    cs = {"ConnectionStrings": {"A": "Host=localhost;Port=5432"}}
    _write(tmp_path, "bin/appsettings.json", cs)
    _write(tmp_path, "a/b/c/d/appsettings.json", cs)
    assert sidecars.dotnet_connection_env(tmp_path, {5432: 9}) == {}
