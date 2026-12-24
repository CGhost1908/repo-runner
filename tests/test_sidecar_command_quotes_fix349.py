"""Fix #349: quoted words in a compose `command:` string reach the sidecar without their quote characters
(RAWeb: `minio server /data/minio --console-address ":8900"` failed with `Unable to split host port ":8900"`).
Offline: tmp_path compose files only."""
from backend.services import compose_details, sidecars


def _infra(tmp_path, command_line):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  store:\n    image: minio/minio\n    ports:\n      - '9000:9000'\n"
        f"    command: {command_line}\n", encoding="utf-8")
    return sidecars.infra_services(tmp_path)


def test_double_quoted_argument_loses_its_quotes(tmp_path):
    infra = _infra(tmp_path, "'minio server /data/minio --console-address \":8900\"'")
    assert infra[0]["command"] == ["minio", "server", "/data/minio", "--console-address", ":8900"]


def test_quoted_argument_with_spaces_stays_one_word(tmp_path):
    infra = _infra(tmp_path, "'sh -c \"echo a && echo b\"'")
    assert infra[0]["command"] == ["sh", "-c", "echo a && echo b"]


def test_plain_command_is_unchanged(tmp_path):
    infra = _infra(tmp_path, "minio server /data")
    assert infra[0]["command"] == ["minio", "server", "/data"]


def test_unbalanced_quote_falls_back_to_whitespace_split():
    assert compose_details.split_command("run --opt \"unclosed value") == ["run", "--opt", '"unclosed', "value"]


def test_list_form_is_passed_through(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  store:\n    image: minio/minio\n    ports:\n      - '9000:9000'\n"
        "    command: ['minio', 'server', '--console-address', ':8900']\n", encoding="utf-8")
    assert sidecars.infra_services(tmp_path)[0]["command"] == ["minio", "server", "--console-address", ":8900"]
