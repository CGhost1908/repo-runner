"""Fix #882: `node_modules` yoksa kuran derleme dosyasina bos birim baglanmaz (iqasport/referee_hub 957d778)."""
import pytest

from backend.services import build_volumes

SCRIPT = "npm install -g yarn; dotnet run --project src/App.csproj"
CONDITION = "<Yarn Command=\"install\" Condition=\" ! Exists('$(FrontendProjectDir)\\node_modules\\')\" />"


def _repo(tmp_path, name, text):
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "ui" / "yarn.lock").write_text("", encoding="utf-8")
    (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("name, text", [("App.csproj", CONDITION), ("build.sh", "if [ ! -d ui/node_modules ]; then yarn; fi")])
def test_no_empty_volume_when_the_build_checks_for_the_folder(tmp_path, name, text):
    assert build_volumes.node_modules(_repo(tmp_path, name, text), SCRIPT) == ((), ())


def test_volume_stays_without_the_check_or_with_our_own_install(tmp_path):
    repo = _repo(tmp_path, "App.csproj", "<Project/>")
    assert len(build_volumes.node_modules(repo, SCRIPT)[0]) == 1
    (repo / "App.csproj").write_text(CONDITION, encoding="utf-8")
    assert len(build_volumes.node_modules(repo, "cd ui && yarn install && cd ..; dotnet run")[0]) == 1


def test_long_folders_get_their_own_volume(tmp_path):
    base = "src/backend/ManagementHub.Serialization/"
    names = {build_volumes.named(tmp_path, base + out).split(":")[0] for out in ("bin", "obj")}
    assert len(names) == 2 and all(build_volumes._NAME.fullmatch(n) for n in names)
