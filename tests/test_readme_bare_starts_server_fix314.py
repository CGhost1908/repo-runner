"""Fix #314: README says the binary starts the server when run without arguments; admin subcommand examples are not picked."""
from backend.services.readme_args import readme_cli_args, readme_cli_plan

README = (
    "## Command line\n\n"
    "Run without arguments, `my_server` (`/app/my-server` in the image) starts the server. The\n"
    "subcommands read the same configuration and exit:\n\n"
    "```text\nmy_server --version\nmy_server invite list\nmy_server peer reset\n```\n"
)


def _w(tmp_path, body):
    (tmp_path / "README.md").write_text(body, encoding="utf-8")


def test_bare_run_wins_over_admin_subcommands(tmp_path):
    _w(tmp_path, README)
    assert readme_cli_plan(tmp_path, ["my_server"]) == ("", None)


def test_without_prose_first_subcommand_unchanged(tmp_path):
    _w(tmp_path, "```text\nmy_server --version\nmy_server invite list\n```\n")
    assert readme_cli_args(tmp_path, ["my_server"]) == "invite list"


def test_prose_naming_other_binary_unchanged(tmp_path):
    _w(tmp_path, README.replace("`my_server` (`/app/my-server`", "`other` (`/app/other`"))
    assert readme_cli_args(tmp_path, ["my_server"]) == "invite list"


def test_server_subcommand_still_preferred_and_port_remapped(tmp_path):
    _w(tmp_path, README.replace("my_server peer reset", "my_server serve --port 80"))
    assert readme_cli_args(tmp_path, ["my_server"], port=9000) == "serve --port 9000"
