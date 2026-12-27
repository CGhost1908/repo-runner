"""Fix #910: yanit vermeyen Maven indirme baglantisi 30 dk degil 60 sn beklenir (geoserver/geoserver-cloud)."""
from backend.services import maven_build


def test_build_gives_up_on_a_silent_connection():
    assert {"-Daether.connector.requestTimeout=60000", "-Daether.transport.http.requestTimeout=60000"} <= set(maven_build.BUILD_FLAGS.split())


def test_scripts_of_the_repo_get_the_same_limit(tmp_path, monkeypatch):
    """Fix #914: `make deps` Maven'i bayraksiz cagirir; sure MAVEN_OPTS ile ulasir."""
    from backend.services import polyglot
    (tmp_path / "pom.xml").write_text("<project><modelVersion>4.0.0</modelVersion><groupId>a</groupId><artifactId>b</artifactId>"
                                      "<version>1</version><dependencies><dependency><groupId>org.springframework.boot</groupId>"
                                      "<artifactId>spring-boot-starter-web</artifactId></dependency></dependencies><build><plugins><plugin>"
                                      "<artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>", encoding="utf-8")
    main = tmp_path / "src/main/java/a/App.java"
    main.parent.mkdir(parents=True)
    main.write_text("package a; @SpringBootApplication class App { public static void main(String[] args) {} }", encoding="utf-8")
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: "docker" if name == "docker" else None)
    script = polyglot.analyze_polyglot(tmp_path, 8300, [], [], True).run_command
    assert script.index("export MAVEN_OPTS=") < script.index("mvn ") and script.count("requestTimeout=60000") >= 4


def test_javadoc_is_not_built():
    """Fix #915: javadoc arsivi uygulamayi calistirmak icin gerekmez."""
    assert "-Dmaven.javadoc.skip=true" in maven_build.BUILD_FLAGS and "-Dmaven.javadoc.skip=true" in maven_build.OPTS_PRELUDE
