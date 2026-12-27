"""Fix #788: Maven derlemesi Docker imaji uretmeye calismaz (terrakube)."""
from backend.services import maven_build


def test_install_flags_skip_container_image_goals():
    flags = maven_build.BUILD_FLAGS.split()
    assert "-Dspring-boot.build-image.skip=true" in flags and "-Djib.skip=true" in flags
    assert "-DskipTests" in flags


def test_plan_command_skips_image_goals_but_keeps_run_step(tmp_path):
    """terrakube-io/terrakube bicimi: build-image-no-fork baglamali api modulu; plan komutu imaj adimini atlar, calistirma adimi kalir."""
    from backend.services import polyglot
    from tests.test_maven_modules_fix421 import _app, _pom, _w
    _w(tmp_path, "pom.xml", _pom(("api",)))
    _app(tmp_path, "api")
    _w(tmp_path, "api/pom.xml", _pom(()).replace("</project>", "<build><plugins><plugin><artifactId>spring-boot-maven-plugin</artifactId>"
                                                  "<executions><execution><goals><goal>build-image-no-fork</goal></goals>"
                                                  "</execution></executions></plugin></plugins></build></project>"))
    plan = polyglot._plan(tmp_path, 8301)
    cmd = plan.get("run_command") or plan.get("command") or str(plan)
    assert "-Dspring-boot.build-image.skip=true" in cmd and "-Djib.skip=true" in cmd
    assert "install" in cmd and "spring-boot:run" in cmd
