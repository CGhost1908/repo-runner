"""Fix #165: uvicorn hedefi yalniz dogrulanabiliyorsa uretilir."""
from backend.api.routes import _prepare_python_cmd_and_env
from backend.services import command_risk
from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _run(tmp_path, files, port=8301):
    for rel, text in files.items():
        _w(tmp_path, rel, text)
    return StackDetector().analyze(tmp_path, port=port)


def test_existing_module_command_unchanged(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\nuvicorn\n",
                           "main.py": "from fastapi import FastAPI\napp = FastAPI()\n"})
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8301"


def test_factory_def_and_reexport_are_verified(tmp_path):
    for i, body in enumerate(("def app():\n    pass\n", "from core.web import app\n",
                              "from core.web import (\n    app,\n)\n")):
        info = _run(tmp_path / str(i), {"requirements.txt": "fastapi\n", "main.py": "# fastapi\n" + body})
        assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8301"


def test_starlette_object_in_src_layout(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\n",
                           "src/pkg/web.py": "from starlette.applications import Starlette\nsvc = Starlette()\n"})
    assert info.run_command == "uvicorn pkg.web:svc --app-dir src --host 0.0.0.0 --port 8301"


def test_missing_module_gives_no_command(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\n", "run.py": "print(1)\n"})
    assert info.run_command is None
    assert any("Fix #165" in n for n in info.detected_files)


def test_wrong_object_name_gives_no_command(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\n", "main.py": "import fastapi\nserver = object\n"})
    assert info.run_command is None


def test_broken_file_does_not_crash(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\ngradio\n", "app.py": "def (:\n  fastapi\n"})
    assert info.run_command is None


def test_gradio_app_runs_as_script(tmp_path):
    body = ("import gradio as gr\nwith gr.Blocks() as demo:\n    pass\n"
            "if __name__ == '__main__':\n    demo.launch(share=False)\n")
    info = _run(tmp_path, {"requirements.txt": "gradio\nfastapi\n", "app.py": body})
    assert info.framework == "gradio"
    assert info.run_command == "GRADIO_SERVER_PORT=8301 GRADIO_SERVER_NAME=0.0.0.0 python app.py"
    assert command_risk.gate([info.run_command], None) is None
    cmd, _ = _prepare_python_cmd_and_env(info.run_command, tmp_path, tmp_path, "app.py", {})
    assert cmd[:2] == ["GRADIO_SERVER_PORT=8301", "GRADIO_SERVER_NAME=0.0.0.0"]
    assert "python" in cmd[2].lower() and cmd[2] != "python"
    assert cmd[3] == "app.py"


def test_launcher_importing_gradio_module(tmp_path):
    info = _run(tmp_path, {
        "requirements.txt": "gradio\nfastapi\n",
        "launch.py": "from pkg.main import main\nif __name__ == '__main__':\n    main()\n",
        "pkg/main.py": "def main():\n    demo = build()\n    demo.launch()\n",
    })
    assert info.run_command.endswith("python launch.py")


def test_nicegui_app_runs_as_script(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "nicegui\nfastapi\n",
                           "main.py": "from nicegui import ui\nui.label('x')\nui.run()\n"})
    assert info.run_command == "python main.py"


def test_playwright_launch_is_not_gradio(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "fastapi\n",
                           "run.py": "p.chromium.launch()\nif __name__ == '__main__':\n    pass\n"})
    assert info.run_command is None


def test_streamlit_unchanged(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "streamlit\n", "app.py": "import streamlit\n"})
    assert info.run_command == "python -m streamlit run app.py --server.port 8301 --server.headless true"
