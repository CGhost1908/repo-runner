"""Fix #119: Streamlit/Gradio dosyasi bulunamazsa hayalet app.py komutu uretilmez."""
import pytest

from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("fw,dep", [("gradio", "gradio>=4"), ("streamlit", "streamlit")])
def test_no_importing_file_means_no_run_command(tmp_path, fw, dep):
    # olioDuan/CiteDeck: arayuz src/citedeck/ui/gradio_app.py icinde, CLI ile aciliyor
    _w(tmp_path, "requirements.txt", f"{dep}\nrequests\n")
    _w(tmp_path, f"src/pkg/ui/{fw}_app.py", f"import {fw}\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == fw
    assert info.run_command is None
    assert any("Fix #119" in m for m in info.detected_files)


@pytest.mark.parametrize("fw,dep,expected", [
    ("gradio", "gradio", "python demo.py"),
    ("streamlit", "streamlit", "python -m streamlit run demo.py --server.port 8000 --server.headless true"),
])
def test_existing_ui_file_still_runs(tmp_path, fw, dep, expected):
    _w(tmp_path, "requirements.txt", f"{dep}\n")
    _w(tmp_path, "demo.py", f"import {fw} as ui\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command == expected
