"""Tests for AiScanMixin (backend/services/detector_ai.py)."""
import json
import re
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_ai import AiScanMixin


@pytest.fixture(autouse=True)
def _no_local_ollama(request, monkeypatch):
    """Isolate scan_ai_requirements tests from localhost:11434 and real ~/.ollama."""
    if request.node.get_closest_marker("real_ollama_state"):
        return
    monkeypatch.setattr(AiScanMixin, "_get_local_ollama_state", lambda self: (False, False, set()))


def test_empty_repo_returns_non_ai_defaults(tmp_path):
    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is False
    assert res["uses_ollama"] is False
    assert res["ai_libraries"] == []
    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None
    assert res["missing_pull_command"] is None


def test_requirements_txt_detects_ai_libraries_and_ollama_usage(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "fastapi==0.115.0\n"
        "langchain-ollama==0.1\n"
        "openai>=1.0.0\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is True
    assert res["uses_ollama"] is True
    assert "langchain-ollama" in res["ai_libraries"]
    assert "openai" in res["ai_libraries"]


def test_requirements_txt_normalizes_underscore_library_name(tmp_path):
    (tmp_path / "requirements.txt").write_text("langchain_ollama==0.1.0\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert "langchain-ollama" in res["ai_libraries"]
    assert res["uses_ollama"] is True


def test_env_example_ollama_model_sets_pull_command(tmp_path):
    (tmp_path / ".env.example").write_text("OLLAMA_MODEL=llama3.2\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    models = {m["name"]: m for m in res["ollama_models"]}
    assert "llama3.2" in models
    assert models["llama3.2"]["pull_command"] == "ollama pull llama3.2"
    assert models["llama3.2"]["source"] == ".env.example"
    assert models["llama3.2"]["is_primary"] is True


def test_env_embedding_model_inferred_as_embedding_role(tmp_path):
    (tmp_path / ".env.example").write_text("EMBEDDING_MODEL=nomic-embed-text\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert models["nomic-embed-text"]["role"] == "embedding"


def test_readme_ollama_pull_command_detected(tmp_path):
    (tmp_path / "README.md").write_text(
        "# Setup\n\nRun `ollama pull qwen2.5:7b` before starting.\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    names = [m["name"] for m in res["ollama_models"]]
    assert "qwen2.5:7b" in names


def test_cloud_and_org_model_names_are_filtered_out(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_HOST=http://localhost:11434\n"
        "OLLAMA_MODEL=gpt-4o\n"
        "OLLAMA_CHAT_MODEL=claude-3\n"
        "LLM_MODEL=openai/gpt-4\n"
        "DEFAULT_MODEL=meta-llama/Llama-3-8B\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["ollama_models"] == []


def test_latest_tag_merges_with_untagged_model_preferring_explicit_tag(tmp_path):
    (tmp_path / ".env.example").write_text("OLLAMA_MODEL=llama3.2\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("ollama pull llama3.2:latest\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert len(res["ollama_models"]) == 1
    assert res["ollama_models"][0]["name"] == "llama3.2:latest"
    assert res["ollama_models"][0]["pull_command"] == "ollama pull llama3.2:latest"


def test_python_chat_ollama_call_detected(tmp_path):
    (tmp_path / "chain.py").write_text(
        "from langchain_ollama import ChatOllama\n"
        'llm = ChatOllama(model="mistral")\n',
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    names = [m["name"] for m in res["ollama_models"]]
    assert "mistral" in names
    assert "langchain-ollama" in res["ai_libraries"]


def test_python_os_getenv_ollama_model_detected(tmp_path):
    (tmp_path / "config.py").write_text(
        "import os\n"
        'MODEL = os.getenv("OLLAMA_MODEL", "phi3")\n',
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    names = [m["name"] for m in res["ollama_models"]]
    assert "phi3" in names


def test_litellm_config_yaml_marks_model_non_primary(tmp_path):
    (tmp_path / "litellm_config.yaml").write_text(
        "model_list:\n"
        "  - model_name: local-llama\n"
        "    litellm_params:\n"
        "      model: ollama/llama3\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert "llama3" in models
    assert models["llama3"]["is_primary"] is False


def test_installed_model_sets_installed_true_and_clears_missing_pull(tmp_path, monkeypatch):
    monkeypatch.setattr(
        AiScanMixin,
        "_get_local_ollama_state",
        lambda self: (True, False, {"llama3.2:latest"}),
    )
    (tmp_path / ".env.example").write_text("OLLAMA_MODEL=llama3.2\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert len(res["ollama_models"]) == 1
    assert res["ollama_models"][0]["installed"] is True
    assert res["missing_pull_command"] is None


def test_shell_metacharacters_rejected_from_models_and_pull_commands(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_MODEL=llama3; rm -rf /\n"
        "OLLAMA_CHAT_MODEL=$(x)\n"
        "OLLAMA_LLM_MODEL=llama3`id`\n"
        "OLLAMA_EMBEDDING_MODEL=a&&b\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    for bad in ("llama3; rm -rf /", "$(x)", "`", "a&&b"):
        assert bad not in (res["combined_pull_command"] or "")
        for m in res["ollama_models"]:
            assert bad not in m["pull_command"]

    name_re = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]+$")
    for m in res["ollama_models"]:
        assert name_re.match(m["name"])


def test_skip_dirs_are_not_scanned(tmp_path):
    (tmp_path / "app.py").write_text('from langchain_ollama import ChatOllama\nChatOllama(model="llama3.2")\n', encoding="utf-8")
    for skip in ("node_modules", ".venv", "tests"):
        d = tmp_path / skip
        d.mkdir()
        (d / "ignored.py").write_text(f'ChatOllama(model="ignored-{skip}")\n', encoding="utf-8")
        (d / "ignored.yaml").write_text(f"model: ollama/ignored-yaml-{skip}\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    names = [m["name"] for m in res["ollama_models"]]
    assert names == ["llama3.2"]


def test_ancestor_directory_matching_skip_dirs_should_not_skip_repo(tmp_path):
    repo = tmp_path / "tests" / "sample_repo"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text('ChatOllama(model="llama3.2")\n', encoding="utf-8")

    res = StackDetector().scan_ai_requirements(repo)

    assert [m["name"] for m in res["ollama_models"]] == ["llama3.2"]


def test_ancestor_directory_matching_skip_dirs_does_not_skip_yaml(tmp_path):
    repo = tmp_path / "build" / "sample_repo"
    repo.mkdir(parents=True)
    (repo / "compose.yml").write_text("model: ollama/qwen2.5\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(repo)

    assert [m["name"] for m in res["ollama_models"]] == ["qwen2.5"]


@pytest.mark.real_ollama_state
def test_get_local_ollama_state_reads_api_tags(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.detector_ai.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no_localappdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    class _FakeResp:
        status = 200

        def read(self):
            return json.dumps({"models": [{"name": "llama3:latest"}]}).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("backend.services.detector_ai.urllib.request.urlopen", lambda req, timeout=0.25: _FakeResp())

    installed, running, models = StackDetector()._get_local_ollama_state()

    assert installed is True
    assert running is True
    assert "llama3" in models
    assert "llama3:latest" in models


@pytest.mark.real_ollama_state
def test_get_local_ollama_state_falls_back_to_manifests_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.detector_ai.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no_localappdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def _raise(*args, **kwargs):
        raise OSError("daemon not running")

    monkeypatch.setattr("backend.services.detector_ai.urllib.request.urlopen", _raise)

    manifest = tmp_path / ".ollama" / "models" / "manifests" / "registry.ollama.ai" / "library" / "qwen" / "7b"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")

    installed, running, models = StackDetector()._get_local_ollama_state()

    assert installed is True
    assert running is False
    assert "qwen:7b" in models


# --- Ek birim testleri (detector_ai.py kapsam artisi) ---


def test_empty_repo_with_local_ollama_running_still_returns_non_ai_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(
        AiScanMixin,
        "_get_local_ollama_state",
        lambda self: (True, True, {"llama3.2:latest"}),
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is False
    assert res["uses_ollama"] is False
    assert res["ollama_installed"] is True
    assert res["ollama_running"] is True
    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None
    assert res["missing_pull_command"] is None


def test_requirements_txt_detects_chromadb_and_skips_comments_and_flags(tmp_path):
    (tmp_path / "requirements.txt").write_text(
        "# langchain-ollama==0.1.0\n"
        "-r base.txt\n"
        "chromadb>=0.5.0 # vector db\n"
        "flask==3.0.0\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is True
    assert res["uses_ollama"] is False
    assert res["ai_libraries"] == ["chromadb"]


def test_pyproject_toml_detects_transformers_and_torch(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\n'
        'name = "ml-app"\n'
        'dependencies = [\n'
        '  "transformers>=4.40.0",\n'
        '  "torch>=2.2.0",\n'
        "]\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is True
    assert res["uses_ollama"] is False
    assert set(res["ai_libraries"]) == {"torch", "transformers"}


def test_frontend_package_json_detects_langchain_ollama_and_openai(tmp_path):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {"@langchain/ollama": "^0.1.0"},
                "devDependencies": {"openai": "^4.0.0"},
            }
        ),
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is True
    assert res["uses_ollama"] is True
    assert set(res["ai_libraries"]) == {"@langchain/ollama", "openai"}


def test_malformed_package_json_is_skipped_without_crashing(tmp_path):
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text("{broken json", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is False
    assert res["uses_ollama"] is False
    assert res["ai_libraries"] == []


def test_env_example_llm_and_embedding_models_roles_and_combined_pull(tmp_path):
    (tmp_path / ".env.example").write_text(
        'export OLLAMA_MODEL="llama3.2:latest" # primary llm\n'
        "OLLAMA_EMBEDDING_MODEL=nomic-embed-text\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["is_ai_project"] is True
    assert res["uses_ollama"] is True
    models = {m["name"]: m for m in res["ollama_models"]}
    assert models["llama3.2:latest"]["role"] == "llm"
    assert models["nomic-embed-text"]["role"] == "embedding"
    assert res["combined_pull_command"] == "ollama pull llama3.2:latest && ollama pull nomic-embed-text"
    assert res["missing_pull_command"] == "ollama pull llama3.2:latest && ollama pull nomic-embed-text"


def test_env_example_rejects_cloud_and_placeholder_models(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_MODEL=gpt-4o\n"
        "OLLAMA_CHAT_MODEL=your-model\n"
        "OLLAMA_LLM_MODEL=your_model\n"
        "LOCAL_MODEL=default\n"
        "DEFAULT_MODEL=none\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None
    assert res["missing_pull_command"] is None


def test_readme_ollama_run_command_detected(tmp_path):
    (tmp_path / "README.md").write_text(
        "Start locally with:\n\n```bash\nollama run deepseek-r1:8b\n```\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    assert len(res["ollama_models"]) == 1
    assert res["ollama_models"][0]["name"] == "deepseek-r1:8b"
    assert res["ollama_models"][0]["pull_command"] == "ollama pull deepseek-r1:8b"
    assert res["ollama_models"][0]["source"] == "README.md"


def test_readme_merges_untagged_and_latest_in_same_file(tmp_path):
    (tmp_path / "README.md").write_text(
        "First: `ollama pull llama3.2:latest`\nThen: `ollama run llama3.2`\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert len(res["ollama_models"]) == 1
    assert res["ollama_models"][0]["name"] == "llama3.2:latest"
    assert res["ollama_models"][0]["pull_command"] == "ollama pull llama3.2:latest"


def test_python_ollama_embeddings_sdk_call_detected(tmp_path):
    (tmp_path / "embedder.py").write_text(
        "import ollama\n"
        'vec = ollama.embeddings(model="nomic-embed-text", prompt="hello")\n',
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert "ollama" in res["ai_libraries"]
    models = {m["name"]: m for m in res["ollama_models"]}
    assert "nomic-embed-text" in models
    assert models["nomic-embed-text"]["role"] == "embedding"


def test_python_config_excludes_openai_and_groq_model_keys(tmp_path):
    (tmp_path / "config.py").write_text(
        'OPENAI_MODEL = "llama3.2"\n'
        'GROQ_MODEL = "mistral"\n'
        'OLLAMA_MODEL = "qwen2.5"\n',
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert [m["name"] for m in res["ollama_models"]] == ["qwen2.5"]


def test_nested_skip_dirs_in_python_and_yaml_are_skipped(tmp_path):
    (tmp_path / "main.py").write_text('ChatOllama(model="phi4")\n', encoding="utf-8")
    for skip in ("tests", ".venv", "node_modules"):
        nested = tmp_path / "sub" / skip / "pkg"
        nested.mkdir(parents=True)
        (nested / "ignored.py").write_text(f'ChatOllama(model="skip-{skip}")\n', encoding="utf-8")
        (nested / "ignored.yml").write_text(f"model: ollama/skip-yml-{skip}\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert [m["name"] for m in res["ollama_models"]] == ["phi4"]


def test_litellm_config_yaml_ollama_chat_phi4_is_non_primary(tmp_path):
    (tmp_path / "litellm_config.yaml").write_text(
        "model_list:\n"
        "  - model_name: phi4-local\n"
        "    litellm_params:\n"
        "      model: ollama_chat/phi4\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert "phi4" in models
    assert models["phi4"]["is_primary"] is False
    assert models["phi4"]["pull_command"] == "ollama pull phi4"


def test_docker_compose_ollama_image_does_not_produce_fake_model(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  ollama:\n"
        "    image: ollama/ollama:latest\n"
        "    ports:\n"
        '      - "11434:11434"\n',
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None


def test_model_validation_accepts_hf_co_quantized_model(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_MODEL=hf.co/org/repo:Q4_K_M\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert len(res["ollama_models"]) == 1
    assert res["ollama_models"][0]["name"] == "hf.co/org/repo:Q4_K_M"
    assert res["ollama_models"][0]["pull_command"] == "ollama pull hf.co/org/repo:Q4_K_M"


def test_model_validation_rejects_local_gguf_url_and_env_var(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_MODEL=./weights/model.gguf\n"
        "OLLAMA_CHAT_MODEL=https://example.com/model.gguf\n"
        "OLLAMA_LLM_MODEL=${MODEL}\n"
        "LOCAL_MODEL=http://localhost:11434/v1\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None


@pytest.mark.real_ollama_state
def test_scan_with_http_api_tags_excludes_installed_from_missing_pull(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.detector_ai.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no_localappdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    class _FakeResp:
        status = 200

        def read(self):
            return json.dumps({"models": [{"name": "llama3.2:latest"}]}).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("backend.services.detector_ai.urllib.request.urlopen", lambda req, timeout=0.25: _FakeResp())

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env.example").write_text(
        "OLLAMA_MODEL=llama3.2:latest\n"
        "OLLAMA_EMBEDDING_MODEL=nomic-embed-text\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(repo)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert models["llama3.2:latest"]["installed"] is True
    assert models["nomic-embed-text"]["installed"] is False
    assert res["missing_pull_command"] == "ollama pull nomic-embed-text"
    assert res["combined_pull_command"] == "ollama pull nomic-embed-text && ollama pull llama3.2:latest"


@pytest.mark.real_ollama_state
def test_get_local_ollama_state_reads_qwen25_7b_manifest_when_http_unreachable(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.detector_ai.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no_localappdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    def _raise(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("backend.services.detector_ai.urllib.request.urlopen", _raise)

    manifest = tmp_path / ".ollama" / "models" / "manifests" / "registry.ollama.ai" / "library" / "qwen2.5" / "7b"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")

    installed, running, models = StackDetector()._get_local_ollama_state()

    assert installed is True
    assert running is False
    assert "qwen2.5:7b" in models


@pytest.mark.real_ollama_state
def test_get_local_ollama_state_reads_hf_co_manifest_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.detector_ai.shutil.which", lambda _: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "no_localappdata"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        "backend.services.detector_ai.urllib.request.urlopen",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("offline")),
    )

    manifest = tmp_path / ".ollama" / "models" / "manifests" / "hf.co" / "org" / "repo" / "Q4_K_M"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")

    installed, running, models = StackDetector()._get_local_ollama_state()

    assert installed is True
    assert running is False
    assert "hf.co/org/repo:q4_k_m" in models


def test_missing_pull_command_ignores_uninstalled_secondary_when_primary_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(
        AiScanMixin,
        "_get_local_ollama_state",
        lambda self: (True, True, {"llama3.2:latest"}),
    )
    (tmp_path / ".env.example").write_text("OLLAMA_MODEL=llama3.2\n", encoding="utf-8")
    (tmp_path / "litellm_config.yaml").write_text("model: ollama_chat/phi4\n", encoding="utf-8")

    res = StackDetector().scan_ai_requirements(tmp_path)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert models["llama3.2"]["installed"] is True
    assert models["llama3.2"]["is_primary"] is True
    assert models["phi4"]["installed"] is False
    assert models["phi4"]["is_primary"] is False
    assert res["combined_pull_command"] == "ollama pull llama3.2"
    assert res["missing_pull_command"] is None


def test_docker_compose_ollama_version_tag_does_not_produce_fake_model(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  ollama:\n"
        "    image: ollama/ollama:0.5.4\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None


def test_docker_compose_ollama_rocm_tag_does_not_produce_fake_model(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  ollama:\n"
        "    image: ollama/ollama:rocm\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None


def test_docker_compose_ollama_latest_with_readme_pull_keeps_only_real_model(tmp_path):
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  ollama:\n"
        "    image: ollama/ollama:latest\n",
        encoding="utf-8",
    )
    (tmp_path / "README.md").write_text(
        "Run `ollama pull llama3.2:latest` before starting.\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["uses_ollama"] is True
    assert [m["name"] for m in res["ollama_models"]] == ["llama3.2:latest"]
    assert res["combined_pull_command"] == "ollama pull llama3.2:latest"


def test_model_validation_rejects_tagged_invalid_tokens(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OLLAMA_MODEL=model:latest\n"
        "OLLAMA_CHAT_MODEL=default:v1\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert res["ollama_models"] == []
    assert res["combined_pull_command"] is None


def test_litellm_config_still_accepts_tagged_ollama_chat_model(tmp_path):
    (tmp_path / "litellm_config.yaml").write_text(
        "model_list:\n"
        "  - model_name: local-phi4\n"
        "    litellm_params:\n"
        "      model: ollama_chat/phi4:14b\n",
        encoding="utf-8",
    )

    res = StackDetector().scan_ai_requirements(tmp_path)

    models = {m["name"]: m for m in res["ollama_models"]}
    assert "phi4:14b" in models
    assert models["phi4:14b"]["is_primary"] is False
    assert models["phi4:14b"]["pull_command"] == "ollama pull phi4:14b"
