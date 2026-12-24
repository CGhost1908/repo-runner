"""Fix #420: mvnw, unzip yokken tar.gz indirip zip ozetiyle karsilastiriyor (turismo, langfuse-otel-java)."""
import pytest

from backend.services import maven_build, polyglot
from backend.services.detector import StackDetector

# ghosthack/turismo mvnw satirlari (only-script 3.3.4)
MVNW = '''#!/bin/sh
# select .zip or .tar.gz
if ! command -v unzip >/dev/null; then
  distributionUrl="${distributionUrl%.zip}.tar.gz"
  distributionUrlName="${distributionUrl##*/}"
fi
'''
URL = "distributionUrl=https://repo.maven.apache.org/maven2/org/apache/maven/apache-maven/3.9.16/apache-maven-3.9.16-bin.zip\n"
SHA = "distributionSha256Sum=" + "5a" * 32 + "\n"
POM = "<project><build><plugins><plugin><artifactId>exec-maven-plugin</artifactId><configuration><mainClass>a.B</mainClass></configuration></plugin></plugins></build></project>"


def _repo(root, props, mvnw=MVNW):
    (root / ".mvn/wrapper").mkdir(parents=True)
    (root / "pom.xml").write_text(POM, encoding="utf-8")
    (root / "mvnw").write_text(mvnw, encoding="utf-8")
    (root / ".mvn/wrapper/maven-wrapper.properties").write_text(props, encoding="utf-8")
    return root


def test_unzip_is_installed_before_the_wrapper_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "docker" if t == "docker" else None)
    stack = StackDetector().analyze(_repo(tmp_path, URL + SHA), 8301)
    script = stack.run_command.split(' sh -c "', 1)[1]
    assert script.index("install -y --no-install-recommends unzip") < script.index("./mvnw")
    assert '"' not in maven_build.UNZIP_PRELUDE and "$" not in maven_build.UNZIP_PRELUDE
    assert any("Fix #420" in d for d in stack.detected_files)


@pytest.mark.parametrize("props,mvnw", [
    (URL, MVNW),                                     # ozet yok: tar.gz sorun cikarmaz
    (URL.replace(".zip", ".tar.gz") + SHA, MVNW),   # ozet tar.gz'ye ait
    (URL + SHA, "#!/bin/sh\nexec java -jar .mvn/wrapper/maven-wrapper.jar\n"),  # eski jar'li wrapper
])
def test_other_wrappers_are_unchanged(tmp_path, props, mvnw):
    repo = _repo(tmp_path, props, mvnw)
    assert not maven_build.mvnw_needs_unzip(repo)
    assert "docker_pre" not in polyglot._plan(repo, 8301)
