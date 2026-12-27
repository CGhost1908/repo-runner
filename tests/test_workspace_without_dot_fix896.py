"""Fix #896: klonlar noktayla baslayan klasorun altina konmaz (Express 5 sendFile 404); dolu eski klasor korunur."""
from backend.config import default_workspace
from tools.trials import loop


def test_new_install_has_no_dot_folder_in_the_path(tmp_path):
    (tmp_path / ".repo-runner" / "workspaces").mkdir(parents=True)
    assert default_workspace(tmp_path) == tmp_path / "repo-runner-workspaces"


def test_existing_projects_are_not_the_default_root_any_more(tmp_path):
    # Fix #897 #896'yi daraltti: dolu eski klasor yeni klonlarin koku olmaz (acilisi test_workspace_root_fix897.py'de)
    (tmp_path / ".repo-runner" / "workspaces" / "app").mkdir(parents=True)
    assert default_workspace(tmp_path) == tmp_path / "repo-runner-workspaces"


def test_trials_use_a_path_without_dot_folders():
    assert not any(part.startswith(".") for part in loop.WORKSPACE.parts)
