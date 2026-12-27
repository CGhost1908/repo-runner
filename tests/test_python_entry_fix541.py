"""Fix #541: bilinen giris adlari disindaki Python sunucu betigi."""
from backend.services import command_risk
from backend.services.detector import StackDetector

GRADIO_APP = "from ui.app import create\nif __name__ == \"__main__\":\n    demo = create()\n    demo.launch(css=1)\n"
LAUNCHER = ('import argparse\ndef main():\n    parser = argparse.ArgumentParser()\n    parser.add_argument("--host")\n'
            '    parser.add_argument("--port", type=int)\n    parser.add_argument("--no-browser", action="store_true")\n'
            '    import uvicorn\n    uvicorn.run(app, port=1)\nif __name__ == "__main__":\n    main()\n')


def _repo(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_script_declared_in_readme(tmp_path):  # GiovanniPasq/agentic-rag-for-dummies
    info = _repo(tmp_path, {"requirements.txt": "gradio\n", "project/app.py": GRADIO_APP,
                            "README.md": "```bash\npython -m venv .venv\npython project/app.py\n```\n"})
    assert info.run_command == "GRADIO_SERVER_PORT=8301 GRADIO_SERVER_NAME=0.0.0.0 python project/app.py"
    assert info.services[0]["run_command"] == info.run_command and info.is_standard
    assert command_risk.gate([info.run_command], None) is None


def test_streamlit_path_from_dockerfile_exec_form(tmp_path):  # machinelearningZH/simply-simplify-language
    info = _repo(tmp_path, {
        "pyproject.toml": '[project]\nname = "x"\ndependencies = ["streamlit"]\n',
        "_streamlit_app/sprache-vereinfachen.py": "import streamlit as st\nst.write(1)\n",
        "Dockerfile": 'FROM python:3.12\nCMD ["streamlit", "run", "_streamlit_app/sprache-vereinfachen.py", "--x=1"]\n'})
    assert info.run_command == ("python -m streamlit run _streamlit_app/sprache-vereinfachen.py "
                                "--server.port 8301 --server.headless true")


def test_launcher_with_port_option(tmp_path):  # vicorio27/cozmo-companion
    info = _repo(tmp_path, {"requirements.txt": "fastapi\nuvicorn\n", "run.py": LAUNCHER,
                            "companion/server.py": "def create():\n    from fastapi import FastAPI\n    return FastAPI()\n"})
    assert info.run_command == "python run.py --host 0.0.0.0 --port 8301 --no-browser"


def test_single_package_launcher_runs_as_module(tmp_path):  # light-and-ray/Minimalistic-Comfy-Wrapper-WebUI
    info = _repo(tmp_path, {"requirements.txt": "gradio\n", "mcww/opts.py": "x = 1\n", "mcww/standalone.py":
                            "from mcww import opts\nfrom mcww.ui import Main\nif __name__ == '__main__':\n    Main().launch()\n"})
    assert info.run_command.endswith("python -m mcww.standalone")


def test_two_nested_candidates_give_no_command(tmp_path):
    info = _repo(tmp_path, {"requirements.txt": "gradio\n", "one/app.py": GRADIO_APP, "two/app.py": GRADIO_APP})
    assert info.run_command is None


def test_declared_script_that_does_not_serve_is_ignored(tmp_path):
    info = _repo(tmp_path, {"requirements.txt": "gradio\n", "README.md": "python tools/convert.py\npython ../x.py\n",
                            "tools/convert.py": "if __name__ == '__main__':\n    print(1)\n"})
    assert info.run_command is None


def test_flask_application_py_from_pyproject(tmp_path):  # roniemartinez/real-time-charts-with-flask
    info = _repo(tmp_path, {"pyproject.toml": '[project]\nname = "x"\ndependencies = ["flask>=3"]\n',
                            "application.py": "from flask import Flask\napplication = Flask(__name__)\n"})
    assert info.run_command == "flask --app application.py run --host=0.0.0.0 --port=8301"
