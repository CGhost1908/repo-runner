"""Fix #540: paketin konsol betigi web sunucusunu aciyorsa komut kaynaktan uretilir."""
from backend.api.routes import _prepare_python_cmd_and_env
from backend.services import command_risk
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager


def _repo(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def _project(script, target, deps='"gradio>=6"', extra=""):
    return f'[project]\nname = "x"\nversion = "1"\ndependencies = [{deps}]\n{extra}\n[project.scripts]\n{script} = "{target}"\n'


ARGPARSE = '''import argparse
def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    p = sub.add_parser("index", help="index")
    p.add_argument("--dir")
    p = sub.add_parser("serve", help="start the web UI")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int)
'''


def test_argparse_subcommand_with_editable_requirements(tmp_path):  # olioDuan/CiteDeck
    info = _repo(tmp_path, {"requirements.txt": "-e .\n", "pyproject.toml": _project("citedeck", "citedeck.cli:main"),
                            "src/citedeck/__init__.py": "", "src/citedeck/cli.py": ARGPARSE})
    assert info.run_command == "citedeck serve --host 0.0.0.0 --port 8301"
    assert info.install_command == "pip install ." and info.is_standard
    assert [(s["role"], s["run_command"], s["port"]) for s in info.services] == [("backend", info.run_command, 8301)]
    assert command_risk.gate([info.install_command, info.run_command], None) is None


def test_click_command_name_and_no_browser_flag(tmp_path):  # jolovicdev/shandu
    cli = ('import click\n@click.group()\ndef cli(): pass\n@cli.command("run")\ndef run_(): pass\n@cli.command("gui")\n'
           '@click.option("--host", default="127.0.0.1")\n@click.option("--port", default=7860)\n'
           '@click.option("--browser/--no-browser", default=False)\ndef gui_command(host, port, browser): pass\n')
    info = _repo(tmp_path, {"pyproject.toml": _project("shandu", "shandu.cli:cli"), "shandu/__init__.py": "",
                            "shandu/cli.py": cli})
    assert info.run_command == "shandu gui --host 0.0.0.0 --port 8301 --no-browser"


def test_typer_function_name_and_matching_extra(tmp_path):  # sting11k/erasedub
    cli = ('import typer\nfrom typing import Annotated\napp = typer.Typer()\n@app.command()\ndef run(): pass\n'
           '@app.command()\ndef webui(ctx: typer.Context, host: Annotated[str, typer.Option()] = "127.0.0.1",\n'
           '          port: Annotated[int, typer.Option(min=1)] = 7860,\n'
           '          open_browser: Annotated[bool, typer.Option("--open/--no-open")] = False): pass\ndef main(): app()\n')
    pyproject = _project("erasedub", "erasedub.cli:main", '"typer"', '[project.optional-dependencies]\nwebui = ["gradio"]')
    info = _repo(tmp_path, {"pyproject.toml": pyproject, "src/erasedub/__init__.py": "", "src/erasedub/cli.py": cli})
    assert info.run_command == "erasedub webui --host 0.0.0.0 --port 8301 --no-open"
    assert info.install_command == "pip install .[webui]"


def test_script_without_subcommand_found_through_imports(tmp_path):  # deadjoe/yue2_groove
    cli = ('import argparse\ndef main():\n    parser = argparse.ArgumentParser()\n    parser.add_argument("--host")\n'
           '    parser.add_argument("--port", type=int)\n    parser.add_argument("--no-preload", action="store_true")\n'
           '    demo.launch(server_port=1)\n')
    info = _repo(tmp_path, {"pyproject.toml": _project("yue2-groove", "yue2_groove.webui:main"),
                            "yue2_groove/__init__.py": "", "yue2_groove/webui/__init__.py": "from .cli import main\n",
                            "yue2_groove/webui/cli.py": cli})
    assert info.run_command == "yue2-groove --host 0.0.0.0 --port 8301 --no-preload"


def test_script_reading_port_from_environment_and_declared_index(tmp_path):  # kekzl/PromptMill
    index = ('\n[[tool.uv.index]]\nname = "llama"\nurl = "https://abetlen.github.io/llama-cpp-python/whl/cpu"\n'
             '[tool.uv.sources]\nllama-cpp-python = { index = "llama" }\n')
    info = _repo(tmp_path, {
        "pyproject.toml": _project("promptmill", "promptmill.__main__:main") + index, "src/promptmill/__init__.py": "",
        "src/promptmill/__main__.py": "from promptmill.settings import S\ndef main():\n    app.launch(port=S.port)\n",
        "src/promptmill/settings.py": 'import os\nclass S:\n    port = int(os.environ.get("SERVER_PORT", "7610"))\n'})
    assert info.run_command == "SERVER_PORT=8301 promptmill"
    assert info.install_command == "pip install . --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu"


def test_cli_without_server_command_gets_no_command(tmp_path):
    cli = ARGPARSE.replace('"serve"', '"export"')
    info = _repo(tmp_path, {"pyproject.toml": _project("tool", "tool.cli:main"), "tool/__init__.py": "", "tool/cli.py": cli})
    assert info.run_command is None


def test_server_command_without_port_option_is_not_invented(tmp_path):
    cli = 'import click\n@click.group()\ndef cli(): pass\n@cli.command("serve")\ndef serve(): pass\n'
    info = _repo(tmp_path, {"pyproject.toml": _project("tool", "tool.cli:cli"), "tool/__init__.py": "", "tool/cli.py": cli})
    assert info.run_command is None


def test_existing_command_is_kept(tmp_path):
    info = _repo(tmp_path, {"pyproject.toml": _project("tool", "tool.cli:main"), "tool/__init__.py": "",
                            "tool/cli.py": ARGPARSE, "app.py": "import gradio as gr\ngr.Interface().launch()\n"})
    assert "app.py" in info.run_command


def test_console_script_resolves_to_virtualenv(tmp_path):
    python_bin = EnvManager().get_python_bin(tmp_path)
    python_bin.parent.mkdir(parents=True)
    script = python_bin.parent / "citedeck.exe"
    for f in (python_bin, script):
        f.write_text("", encoding="utf-8")
    cmd, _ = _prepare_python_cmd_and_env("PORT=1 citedeck serve --port 8301", tmp_path, tmp_path, None, {})
    assert cmd == ["PORT=1", str(script), "serve", "--port", "8301"]
    cmd, _ = _prepare_python_cmd_and_env("npm run dev", tmp_path, tmp_path, None, {})
    assert cmd[0] == "npm"
