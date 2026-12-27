"""Fix #489: README'nin yazdigi `cp .env.example apps/api/.env` uygulanir."""
from backend.api import routes
from backend.services import readme_env_copy as rec

# palavido-dev/gratis-gis README "Developer quick start"
README = """```bash
git clone https://github.com/palavido-dev/gratis-gis.git
pnpm install
cp .env.example apps/portal-api/.env
cp .env.example apps/portal-web/.env
cp .env.example ../outside/.env
cp package.json apps/portal-web/.env.local
cp .env.example apps/missing/.env
pnpm infra:up
```
"""


def _repo(tmp_path):
    for d in ("apps/portal-api", "apps/portal-web"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".env.example").write_text("DATABASE_URL=postgresql://g:devpassword@localhost:5432/g\n", encoding="utf-8")
    return tmp_path


def test_copies_what_the_readme_says(tmp_path):
    repo, log = _repo(tmp_path), []
    made = rec.provision_documented_env_copies(repo, log.append)
    assert [p.relative_to(repo).as_posix() for p in made] == ["apps/portal-api/.env", "apps/portal-web/.env"]
    assert "DATABASE_URL=" in (repo / "apps/portal-api/.env").read_text(encoding="utf-8") and len(log) == 2
    assert not any("devpassword" in line for line in log)
    assert not (repo / "apps/portal-web/.env.local").exists() and not (tmp_path.parent / "outside").exists()


def test_existing_file_is_never_overwritten(tmp_path):
    repo = _repo(tmp_path)
    (repo / "apps/portal-api/.env").write_text("MINE=1\n", encoding="utf-8")
    assert len(rec.provision_documented_env_copies(repo)) == 1
    assert (repo / "apps/portal-api/.env").read_text(encoding="utf-8") == "MINE=1\n"


def test_wired_into_env_sync(tmp_path):
    repo = _repo(tmp_path)
    routes._sync_env_vars_to_files([repo], {}, log_cb=lambda m: None, repo_root=repo)
    assert (repo / "apps/portal-api/.env").is_file()
