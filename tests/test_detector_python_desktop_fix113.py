"""Tests for Fix #113: Python GUI / PyInstaller .spec / cv2.imshow desktop classification."""
from pathlib import Path

from backend.services.desktop_runner import select_desktop_plan
from backend.services.detector import StackDetector


def test_face_blur_app_layout_detected_as_desktop(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("opencv-python==4.9.0.80\nnumpy\n", encoding="utf-8")
    (tmp_path / "main.spec").write_text("# PyInstaller spec\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text(
        "import cv2\n"
        "cap = cv2.VideoCapture(0)\n"
        "ret, frame = cap.read()\n"
        "cv2.imshow('Face Blur', frame)\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "desktop"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert select_desktop_plan(tmp_path) is None
    assert any("main.spec" in f and "cv2.imshow" in f for f in info.detected_files)


def test_tkinter_app_without_requirements_detected_as_desktop(tmp_path: Path):
    (tmp_path / "main.py").write_text(
        "import tkinter as tk\n"
        "root = tk.Tk()\n"
        "root.mainloop()\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "desktop"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []


def test_pyqt6_and_pyside6_apps_detected_as_desktop(tmp_path: Path):
    pyqt_dir = tmp_path / "pyqt_app"
    pyqt_dir.mkdir()
    (pyqt_dir / "requirements.txt").write_text("PyQt6>=6.6\n", encoding="utf-8")
    (pyqt_dir / "main.py").write_text("from PyQt6.QtWidgets import QApplication\n", encoding="utf-8")

    info1 = StackDetector().analyze(pyqt_dir, port=8000)
    assert info1.framework == "desktop"
    assert info1.run_command is None

    pyside_dir = tmp_path / "pyside_app"
    pyside_dir.mkdir()
    (pyside_dir / "pyproject.toml").write_text(
        '[project]\nname = "gui-tool"\ndependencies = ["PySide6>=6.5"]\n',
        encoding="utf-8",
    )
    (pyside_dir / "app.py").write_text("import PySide6\n", encoding="utf-8")

    info2 = StackDetector().analyze(pyside_dir, port=8000)
    assert info2.framework == "desktop"
    assert info2.run_command is None


def test_flask_with_opencv_preserves_flask(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("flask\nopencv-python\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "from flask import Flask\nimport cv2\napp = Flask(__name__)\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "flask"
    assert info.run_command is not None
    assert "flask" in info.run_command


def test_fastapi_with_pyinstaller_spec_preserves_fastapi(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "app.spec").write_text("# spec\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "fastapi"
    assert info.run_command is not None
    assert "uvicorn" in info.run_command


def test_headless_opencv_without_imshow_or_spec_is_not_desktop(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("opencv-python-headless\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import cv2\n"
        "img = cv2.imread('in.png')\n"
        "cv2.imwrite('out.png', img)\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "generic_python"
    assert info.framework != "desktop"
    assert info.run_command == "python main.py"


def test_streamlit_with_pyqt5_preserves_streamlit(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("streamlit\nPyQt5\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("import streamlit as st\nst.title('Demo')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "streamlit"
    assert info.run_command is not None
    assert "streamlit" in info.run_command


def test_customtkinter_wx_kivy_and_cv2_imshow_without_spec(tmp_path: Path):
    ctk_dir = tmp_path / "ctk"
    ctk_dir.mkdir()
    (ctk_dir / "requirements.txt").write_text("customtkinter==5.2.0\n", encoding="utf-8")
    (ctk_dir / "main.py").write_text("import customtkinter\n", encoding="utf-8")
    assert StackDetector().analyze(ctk_dir, port=8000).framework == "desktop"

    wx_dir = tmp_path / "wx_app"
    wx_dir.mkdir()
    (wx_dir / "requirements.txt").write_text("wxPython\n", encoding="utf-8")
    (wx_dir / "main.py").write_text("import wx\napp = wx.App()\n", encoding="utf-8")
    assert StackDetector().analyze(wx_dir, port=8000).framework == "desktop"

    kivy_dir = tmp_path / "kivy_app"
    kivy_dir.mkdir()
    (kivy_dir / "requirements.txt").write_text("kivy\n", encoding="utf-8")
    assert StackDetector().analyze(kivy_dir, port=8000).framework == "desktop"

    imshow_dir = tmp_path / "imshow_only"
    imshow_dir.mkdir()
    (imshow_dir / "requirements.txt").write_text("opencv-python\n", encoding="utf-8")
    (imshow_dir / "main.py").write_text("import cv2\ncv2.imshow('win', None)\n", encoding="utf-8")
    assert StackDetector().analyze(imshow_dir, port=8000).framework == "desktop"


def test_web_server_code_in_entrypoint_blocks_desktop_override(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("opencv-python\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "import http.server\nimport tkinter\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "generic_python"
