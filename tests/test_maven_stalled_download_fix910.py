"""Fix #910: yanit vermeyen Maven indirme baglantisi 30 dk degil 60 sn beklenir (geoserver/geoserver-cloud)."""
from backend.services import maven_build


def test_build_gives_up_on_a_silent_connection():
    assert {"-Daether.connector.requestTimeout=60000", "-Daether.transport.http.requestTimeout=60000"} <= set(maven_build.BUILD_FLAGS.split())
