"""Fix #842: Maven derlemesi birim ve tumlestirme testlerini birlikte atlar."""
from backend.services import maven_build


def test_build_skips_unit_and_integration_tests():
    assert {"-DskipTests", "-DskipITs"} <= set(maven_build.BUILD_FLAGS.split())
