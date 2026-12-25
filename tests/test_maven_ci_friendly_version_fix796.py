"""Fix #796: `${revision}` surumlu cok modullu proje kurulurken POM'lar duzlestirilir (terrakube)."""
import pytest

from backend.services import maven_build


@pytest.mark.parametrize("version, plugin, expected", [
    ("${revision}", "", True),
    ("1.0${changelist}", "", True),
    ("${revision}", "<artifactId>flatten-maven-plugin</artifactId>", False),
    ("2.34.0", "", False),
    ("${jackson.version}", "", False),
])
def test_flatten_only_for_ci_friendly_versions(tmp_path, version, plugin, expected):
    (tmp_path / "pom.xml").write_text(f"<project><version>{version}</version>{plugin}</project>", encoding="utf-8")
    assert bool(maven_build.flatten_goal(tmp_path)) is expected


def test_no_pom_means_no_flatten(tmp_path):
    assert maven_build.flatten_goal(tmp_path) == ""
