"""Fix #620: giris betiginin andigi gereksinim dosyasi (mason369/AI-RVC d8c67a7). Ag ve pip yok."""
import pytest

from backend.services.detector import StackDetector

# app.py'nin gercek satirlari (17-30)
APP = '''import os
os.environ["GRADIO_SERVER_PORT"] = "7860"
# requirements_hf.txt 使用 audio-separator[cpu]，Space 默认明确走 CPU。
if __name__ == "__main__":
    from ui.app import launch
    launch(host="0.0.0.0", port=7860)
'''
REQ = """# RVC AI
torch>=2.3,<3; sys_platform != "darwin" or platform_machine != "arm64"
gradio==5.49.1
fastapi>=0.115,<1
numpy>=2,<3          # audio-separator 0.47.0 / Gradio 5 compatibility
audio-separator==0.47.0        # install.py adds cpu/gpu/dml extra for the selected backend
"""
REQ_HF = """--extra-index-url https://download.pytorch.org/whl/cpu
torch==2.11.0+cpu
gradio==5.49.1
fastapi>=0.115,<1
numpy>=2,<3
audio-separator[cpu]==0.47.0
"""


def _repo(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_requirements_file_named_by_the_entry_script_is_installed(tmp_path):
    info = _repo(tmp_path, {"app.py": APP, "requirements.txt": REQ, "requirements_hf.txt": REQ_HF, "requirements_cuda.txt": REQ})
    assert info.install_command == "pip install -r requirements_hf.txt"
    assert "app.py" in info.run_command
    assert any("#620" in f for f in info.detected_files)


@pytest.mark.parametrize("files", [
    {"app.py": APP, "requirements.txt": REQ},  # anilan dosya yok
    {"app.py": APP + "# requirements_cuda.txt\n", "requirements.txt": REQ, "requirements_hf.txt": REQ_HF,
     "requirements_cuda.txt": REQ},  # iki aday: belirsiz
    {"app.py": APP + "# pip install -r requirements.txt\n", "requirements.txt": REQ, "requirements_hf.txt": REQ_HF},
    {"app.py": APP, "requirements.txt": REQ, "requirements_hf.txt": "audio-separator[cpu]\n"},  # yalniz ek liste
    {"app.py": APP.replace("_hf", "-dev"), "requirements.txt": REQ, "requirements-dev.txt": REQ_HF},  # gelistirme dosyasi
])
def test_ambiguous_or_partial_mentions_keep_requirements_txt(tmp_path, files):
    assert _repo(tmp_path, files).install_command == "pip install -r requirements.txt"
