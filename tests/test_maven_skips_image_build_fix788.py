"""Fix #788: Maven derlemesi Docker imaji uretmeye calismaz (terrakube)."""
from backend.services import maven_build


def test_install_flags_skip_container_image_goals():
    flags = maven_build.BUILD_FLAGS.split()
    assert "-Dspring-boot.build-image.skip=true" in flags and "-Djib.skip=true" in flags
    assert "-DskipTests" in flags
