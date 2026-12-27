"""Fix #106: iter_repo_files ortak dizin budama ve detector_env / detector_ai tarama testleri."""
import os
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.stack_info import REPO_SKIP_DIRS, iter_repo_files


def test_scan_env_prunes_node_modules_with_zero_entries_and_finds_vite_var(tmp_path, monkeypatch):
    for i in range(500):
        pkg_dir = tmp_path / "node_modules" / f"pkg{i}"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "index.js").write_text(f"export const x{i} = process.env.REACT_APP_NOISE_{i};\n", encoding="utf-8")

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "app.js").write_text("const url = import.meta.env.VITE_API_URL;\n", encoding="utf-8")

    entered_node_modules = 0
    real_walk = os.walk

    def counting_walk(top, *args, **kwargs):
        for root, dirs, files in real_walk(top, *args, **kwargs):
            nonlocal entered_node_modules
            if "node_modules" in Path(root).parts:
                entered_node_modules += 1
            yield root, dirs, files

    monkeypatch.setattr(os, "walk", counting_walk)

    res = StackDetector().scan_env_variables(tmp_path)
    keys = {item["key"] for item in res}

    assert entered_node_modules == 0
    assert "VITE_API_URL" in keys
    assert not any(k.startswith("REACT_APP_NOISE_") for k in keys)


def test_iter_repo_files_prunes_bin_obj_and_vendor(tmp_path):
    for rel in ("bin", "obj", "vendor", "sub/Bin", "sub/VENDOR"):
        d = tmp_path / rel
        d.mkdir(parents=True)
        (d / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    src = tmp_path / "src"
    src.mkdir()
    kept = src / "main.py"
    kept.write_text("x = 1\n", encoding="utf-8")

    found = list(iter_repo_files(tmp_path, (".py",)))
    assert found == [kept]


def test_iter_repo_files_keeps_github_workflows_but_prunes_other_dot_dirs(tmp_path):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    yml = wf / "x.yml"
    yml.write_text("name: ci\n", encoding="utf-8")

    hidden = tmp_path / ".hidden_cache"
    hidden.mkdir()
    (hidden / "secret.yml").write_text("name: skip\n", encoding="utf-8")

    found = list(iter_repo_files(tmp_path, (".yml", ".yaml")))
    assert found == [yml]


def test_iter_repo_files_max_files_stops_at_exact_limit(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for i in range(12):
        (src / f"f{i:02d}.py").write_text("pass\n", encoding="utf-8")

    found = list(iter_repo_files(tmp_path, (".py",), max_files=5))
    assert len(found) == 5
    assert [p.name for p in found] == ["f00.py", "f01.py", "f02.py", "f03.py", "f04.py"]


def test_iter_repo_files_collects_js_and_ts_in_single_pass(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.js").write_text("", encoding="utf-8")
    (src / "b.ts").write_text("", encoding="utf-8")
    (src / "c.jsx").write_text("", encoding="utf-8")
    (src / "d.TSX").write_text("", encoding="utf-8")
    (src / "e.py").write_text("", encoding="utf-8")

    walk_calls = 0
    real_walk = os.walk

    def counting_walk(*args, **kwargs):
        nonlocal walk_calls
        walk_calls += 1
        return real_walk(*args, **kwargs)

    monkeypatch.setattr(os, "walk", counting_walk)

    found = list(iter_repo_files(tmp_path, (".js", ".jsx", ".ts", ".tsx")))
    assert walk_calls == 1
    assert [p.name for p in found] == ["a.js", "b.ts", "c.jsx", "d.TSX"]


def test_iter_repo_files_handles_unreadable_dir_onerror_without_crashing(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    ok_file = src / "ok.py"
    ok_file.write_text("pass\n", encoding="utf-8")

    def fake_walk(top, topdown=True, followlinks=False, onerror=None):
        if onerror is not None:
            onerror(PermissionError("denied"))
        yield str(tmp_path), ["src"], []
        yield str(src), [], ["ok.py"]

    monkeypatch.setattr(os, "walk", fake_walk)

    found = list(iter_repo_files(tmp_path, (".py",)))
    assert found == [ok_file]


def test_iter_repo_files_order_is_deterministic(tmp_path):
    for sub in ("z_dir", "a_dir", "m_dir"):
        d = tmp_path / sub
        d.mkdir()
        for fname in ("z.py", "a.py", "m.py"):
            (d / fname).write_text("pass\n", encoding="utf-8")

    first = list(iter_repo_files(tmp_path, (".py",)))
    second = list(iter_repo_files(tmp_path, (".py",)))
    assert first == second
    assert [p.relative_to(tmp_path).as_posix() for p in first] == [
        "a_dir/a.py", "a_dir/m.py", "a_dir/z.py",
        "m_dir/a.py", "m_dir/m.py", "m_dir/z.py",
        "z_dir/a.py", "z_dir/m.py", "z_dir/z.py",
    ]


def test_detector_ai_ignores_venv_chat_ollama_and_detects_src_llm(tmp_path):
    venv_lib = tmp_path / ".venv" / "lib"
    venv_lib.mkdir(parents=True)
    (venv_lib / "x.py").write_text('llm = ChatOllama(model="fake-venv-model:7b")\n', encoding="utf-8")

    src = tmp_path / "src"
    src.mkdir()
    (src / "llm.py").write_text('from langchain_ollama import ChatOllama\nllm = ChatOllama(model="qwen2.5:7b")\n', encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)
    model_names = [m["name"] for m in res.get("ollama_models", [])]

    assert "qwen2.5:7b" in model_names
    assert "fake-venv-model:7b" not in model_names
    assert "env" not in REPO_SKIP_DIRS
