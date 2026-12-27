"""Fix #472: belgede tam ornegi verilen eksik yapilandirma dosyasi (opendatateam/udata docs/getting-started.md)."""
import pytest

from backend.api import routes
from backend.services import documented_config as dc

DOC = """udata uses a config file called `udata.cfg` and a custom directory as a base for its filesystem.

```shell
$UDATA_WORKSPACE
└── udata
```

A sample content of `udata.cfg` for local development is shown below.

```shell
from udata.settings import Defaults

SECRET_KEY='generated-secret'
API_TOKEN_SECRET='another-generated-secret'
```

This defines the URL.
"""
APP = 'settings = os.environ.get("UDATA_SETTINGS", join(os.getcwd(), "udata.cfg"))\n'


def _repo(tmp_path, doc=DOC, app=APP):
    (tmp_path / "docs").mkdir()
    (tmp_path / "udata").mkdir()
    (tmp_path / "docs" / "getting-started.md").write_text(doc, encoding="utf-8")
    (tmp_path / "udata" / "app.py").write_text(app, encoding="utf-8")
    return tmp_path


def test_env_sync_step_creates_the_documented_file(tmp_path):
    repo, logs = _repo(tmp_path), []
    routes._sync_env_vars_to_files([repo], {}, log_cb=logs.append, repo_root=repo)
    text = (repo / "udata.cfg").read_text(encoding="utf-8")
    assert text.startswith("from udata.settings import Defaults\n") and "API_TOKEN_SECRET='another-generated-secret'" in text
    assert "WORKSPACE" not in text and any("Fix #472" in x for x in logs) and not any("generated-secret" in x for x in logs)


def test_existing_file_is_untouched(tmp_path):
    repo = _repo(tmp_path)
    (repo / "udata.cfg").write_text("MINE=1\n", encoding="utf-8")
    assert dc.provision(repo) == [] and (repo / "udata.cfg").read_text(encoding="utf-8") == "MINE=1\n"


@pytest.mark.parametrize("doc,app", [
    (DOC, "x = 1\n"),                                                                       # kod dosyayi okumuyor
    ("Example: add this to `udata.cfg`\n\n```\nA=1\n```\n", APP),                           # ekleme, tam dosya degil
    ("An example of `udata.cfg`:\n\n```\nA=1\n...\n```\n", APP),                            # kesik ornek
    ("Edit `udata.cfg` as you like.\n\n```\nA=1\n```\n", APP),
    ("An example of `../udata.cfg`:\n\n```\nA=1\n```\n", APP)])
def test_uncertain_samples_are_ignored(tmp_path, doc, app):
    assert dc.provision(_repo(tmp_path, doc, app)) == []
