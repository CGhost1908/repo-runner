"""Fix #576: `TREE must be specified` -> depodaki GRAMPSWEB_TREE (gunluk: gramps-web-api 4c206d0)."""
import pytest

from backend.services import named_env_retry as ner

LOG = ['  File "/app/src/gramps_webapi/app.py", line 121, in create_app',
       '    raise ValueError(f"{option} must be specified")', "ValueError: TREE must be specified",
       "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
COMPOSE = """services:
  devcontainer:
    environment:
      GRAMPSHOME: /workspaces/web-api/data/
      GRAMPSWEB_BASE_URL: http://localhost:5555
      GRAMPSWEB_TREE: "*"
      GRAMPSWEB_MEDIA_PREFIX_TREE: true
      GRAMPSWEB_CORS_ORIGINS: "*"
"""


def _repo(tmp_path, text=COMPOSE):
    (tmp_path / ".devcontainer").mkdir()
    (tmp_path / ".devcontainer" / "docker-compose.yml").write_text(text, encoding="utf-8")
    return tmp_path


def test_prefixed_name_is_given_once(tmp_path):
    repo, run = _repo(tmp_path), {}
    assert ner.plan(run, LOG, repo, repo, True) == ({"GRAMPSWEB_TREE": "*"}, ".devcontainer/docker-compose.yml")
    assert ner.plan(run, LOG, repo, repo, True) is None


def test_env_sample_counts_too(tmp_path):
    (tmp_path / ".env.example").write_text("APPX_TREE=a\nAPPX_B=1\nAPPX_C=2\nAPPX_D=3\n", encoding="utf-8")
    assert ner.plan({}, LOG, tmp_path, tmp_path, True)[0] == {"APPX_TREE": "a"}


@pytest.mark.parametrize("text", [
    COMPOSE.replace('GRAMPSWEB_TREE: "*"', "OTHER: x"), COMPOSE.replace('"*"\n      GRAMPSWEB_M', '"${TREE}"\n      GRAMPSWEB_M'),
    "services: {a: {environment: {CHRISTMAS_TREE: big}}}"])
def test_unrelated_or_empty_names_are_not_used(tmp_path, text):
    repo = _repo(tmp_path, text)
    assert ner.plan({}, LOG, repo, repo, True) is None
