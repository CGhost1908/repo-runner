"""Polyglot ekosistem öncelik matrisi: `polyglot._plan` iki ya da daha çok ekosistem işareti bir arada
olduğunda hangisini seçer?

Gerçek sıra (backend/services/polyglot.py):
  Cargo.toml :612 -> go.mod :622 -> PRE_MODULE_GO_MARKERS :628 -> pom.xml :638 (spring-boot :640)
  -> build.gradle/.kts :645 (Android ise None :646) -> Gemfile+jekyll/github-pages :653
  -> Gemfile :657 (rails :658) -> Gemfile'sız sinatra *.rb / config.ru :662-669 -> hugo :670-673
  -> composer.json/index.php :674-681 -> package.json yoksa Deno *.ts :682-688 -> deno.json/jsonc :689-692.
detector.py `_analyze_raw`: polyglot (:351-353) Node'dan (:357) önce denenir.

Hiçbir test ağ, docker ya da alt süreç kullanmaz: subprocess.run/Popen/check_output/call kaydeden
ve hata fırlatan sahteyle değiştirilir ve her testin sonunda çağrılmadığı doğrulanır. _hugo_image,
EnvManager.repo_commit_date üzerinden `git log` çağırdığı için hugo testinde o yardımcı sabitlenir.
_cargo_run / readme_cli_plan / go_ldflags yalnız dosya okur (which ya da alt süreç yok).
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.services.polyglot import _plan

PORT = 8000
CARGO = '[package]\nname = "srv"\nversion = "0.1.0"\nedition = "2021"\n'
GOMOD = "module example.com/srv\n\ngo 1.21\n"
GO_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8000", nil) }\n'
POM = "<project><modelVersion>4.0.0</modelVersion><artifactId>app</artifactId></project>\n"
SPRING_POM = ("<project><parent><groupId>org.springframework.boot</groupId>"
              "<artifactId>spring-boot-starter-parent</artifactId></parent></project>\n")
PKG = json.dumps({"name": "app", "private": True, "scripts": {"dev": "vite", "build": "vite build"},
                  "devDependencies": {"vite": "^5.0.0"}})


class _SubprocessCalled(AssertionError):
    pass


@pytest.fixture
def no_subprocess(monkeypatch):
    """subprocess giriş noktalarını kaydeden + fırlatan sahteyle değiştirir; test sonunda boş olmalı."""
    calls = []

    def _fake(name):
        def _inner(*args, **kwargs):
            calls.append((name, args))
            raise _SubprocessCalled(f"subprocess.{name} çağrıldı: {args!r}")
        return _inner

    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _fake(name))
    yield calls
    assert calls == [], f"alt süreç çağrıldı: {calls}"


def _write(root: Path, files: dict) -> Path:
    for name, body in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if body is None:
            p.mkdir(exist_ok=True)
        else:
            p.write_text(body, encoding="utf-8")
    return root


# (1) Tasarım kararı: Cargo.toml, go.mod'dan önce. İki işaret bir aradaysa Rust kazanır. Go'yu yanında
# taşıyan Rust depolarında go.mod genellikle yardımcı araç ya da örnek içindir; Cargo yapılandırması kökteki
# asıl derleme birimini tanımlar. Sıra :612 -> :622 olarak sabitlenir.
def test_precedence_cargo_beats_go_mod(tmp_path, no_subprocess):
    plan = _plan(_write(tmp_path, {"Cargo.toml": CARGO, "go.mod": GOMOD, "main.go": GO_MAIN}), PORT)
    assert plan["framework"] == "rust"
    assert plan["run"].startswith("cargo run")


# (15) Aynı tasarım kararı modül öncesi Go (dep/Gopkg.toml) için de geçerli: :612 -> :628.
def test_precedence_cargo_beats_gopkg_toml(tmp_path, no_subprocess):
    plan = _plan(_write(tmp_path, {"Cargo.toml": CARGO, "Gopkg.toml": 'name = "x"\n', "main.go": GO_MAIN}), PORT)
    assert plan["framework"] == "rust"
    assert plan["install"] == "cargo build"
    assert plan["run"].startswith("cargo run")


# (2) Maven, Gradle'dan önce (:638 -> :645).
def test_precedence_pom_beats_build_gradle(tmp_path, no_subprocess):
    plan = _plan(_write(tmp_path, {"pom.xml": POM, "build.gradle": "apply plugin: 'java'\n"}), PORT)
    assert plan["framework"] == "java_maven"
    assert plan["run"] == "mvn -q exec:java"


# (3) spring-boot alt dizesi (:640) port bayrağını taşır; frontend/package.json Java'yı geçmez.
def test_precedence_spring_pom_with_frontend_package_json(tmp_path, no_subprocess):
    plan = _plan(_write(tmp_path, {"pom.xml": SPRING_POM, "frontend/package.json": PKG}), PORT)
    assert plan["framework"] == "java_maven"
    assert "spring-boot:run" in plan["run"]
    assert f"--server.port={PORT}" in plan["run"]


# (4) Android Gradle projesi Gemfile'a (fastlane) düşmeden None döner (:646-647); Android kapsam dışı.
def test_precedence_android_gradle_with_fastlane_gemfile_is_none(tmp_path, no_subprocess):
    files = {"build.gradle": "apply plugin: 'com.android.application'\n",
             "Gemfile": "source 'https://rubygems.org'\ngem 'fastlane'\n"}
    assert _plan(_write(tmp_path, files), PORT) is None


# (5) Jekyll Gemfile'ı package.json'a rağmen jekyll (:653).
def test_precedence_jekyll_gemfile_with_package_json(tmp_path, no_subprocess):
    files = {"Gemfile": "source 'https://rubygems.org'\ngem 'jekyll', '~> 4.3'\n", "package.json": PKG}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "jekyll"
    assert plan["run"].startswith("bundle exec jekyll serve")


# (6) Rails Gemfile + package.json: _plan ruby_rails, detector düzeyinde de Node kazanmaz (:351 < :357).
def test_precedence_rails_gemfile_beats_node_in_detector(tmp_path, monkeypatch, no_subprocess):
    files = {"Gemfile": "source 'https://rubygems.org'\ngem 'rails', '~> 7.1'\n", "package.json": PKG}
    _write(tmp_path, files)
    plan = _plan(tmp_path, PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"].startswith("bundle exec rails server")

    from backend.services import node_pm
    from backend.services.detector import StackDetector
    from backend.services.env_manager import EnvManager
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/fake/bin/{name}")
    # analyze() sonundaki _apply_node_era `node --version` ve `git log` çalıştırır: ikisi de sabitlenir
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 22)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: "2025-01-01"))
    info = StackDetector().analyze(tmp_path, PORT)
    assert info.framework == "ruby_rails"
    assert "rails server" in info.run_command
    assert "vite" not in (info.run_command or "")


# (7a) Açık iş 24: "rails" alt dizesi (:658) sprockets-rails gem adına da eşleşir.
@pytest.mark.xfail(strict=True, reason="Açık iş 24: polyglot.py:658 rails alt dize eşleşmesi")
def test_precedence_sinatra_with_sprockets_rails_is_rack(tmp_path, no_subprocess):
    files = {"Gemfile": "source 'https://rubygems.org'\ngem 'sinatra'\ngem 'sprockets-rails'\n"}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"].startswith("bundle exec rackup")


# (7b) Açık iş 24: yorumdaki "rails" kelimesi (:658) Rails seçtirir.
@pytest.mark.xfail(strict=True, reason="Açık iş 24: polyglot.py:658 rails alt dize eşleşmesi")
def test_precedence_sinatra_with_rails_comment_is_rack(tmp_path, no_subprocess):
    files = {"Gemfile": "source 'https://rubygems.org'\n# rails yok\ngem 'sinatra'\n"}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "ruby_rack"
    assert plan["run"].startswith("bundle exec rackup")


# (8) Açık iş 24: yorumdaki "jekyll" kelimesi (:653) Rails uygulamasını Jekyll'e çevirir.
@pytest.mark.xfail(strict=True, reason="Açık iş 24: polyglot.py:653 jekyll alt dize eşleşmesi")
def test_precedence_rails_with_jekyll_comment_is_rails(tmp_path, no_subprocess):
    files = {"Gemfile": "source 'https://rubygems.org'\n# jekyll değil\ngem 'rails'\n"}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"].startswith("bundle exec rails server")


# (9) Laravel: composer.json + artisan + vite'li package.json -> php artisan serve (:675-676).
def test_precedence_laravel_artisan_with_vite_package_json(tmp_path, no_subprocess):
    files = {"composer.json": '{"require": {"laravel/framework": "^11.0"}}', "artisan": "#!/usr/bin/env php\n",
             "package.json": PKG}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "php"
    assert plan["run"].startswith("php artisan serve")
    assert plan["install"] == "composer install --no-interaction"


# (10) Yalnız index.php: kurulum yok, belge kökü "." (:678-680).
def test_precedence_index_php_only_docroot_dot(tmp_path, no_subprocess):
    plan = _plan(_write(tmp_path, {"index.php": "<?php echo 'hi';\n"}), PORT)
    assert plan["framework"] == "php"
    assert plan["install"] is None
    assert plan["run"].startswith(f"php -S 0.0.0.0:{PORT}")
    assert plan["run"].endswith("-t .")


# (11) composer.json + public/ -> belge kökü public (:678).
def test_precedence_composer_with_public_dir(tmp_path, no_subprocess):
    files = {"composer.json": "{}", "public": None, "public/index.php": "<?php\n"}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "php"
    assert plan["run"].endswith("-t public")


# (12) Tasarım kararı: açık deno.json (start görevi) package.json'a rağmen Deno (:689-691).
def test_precedence_deno_json_with_package_json_is_deno(tmp_path, no_subprocess):
    files = {"deno.json": '{"tasks": {"start": "deno run -A main.ts"}}', "package.json": PKG,
             "main.ts": "Deno.serve(() => new Response('ok'));\n"}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "deno"
    assert plan["run"] == "deno task start"


# (13) package.json + Deno kullanan main.ts, deno.json yok -> None, Node'a bırakılır (:683).
def test_precedence_deno_ts_with_package_json_left_to_node(tmp_path, no_subprocess):
    files = {"package.json": PKG, "main.ts": "Deno.serve(() => new Response('ok'));\n"}
    assert _plan(_write(tmp_path, files), PORT) is None


# (14a) hugo.toml + content/ + layouts/, Gemfile yok -> hugo (:670-673).
def test_precedence_hugo_toml_with_layouts(tmp_path, monkeypatch, no_subprocess):
    from backend.services.env_manager import EnvManager
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: "2025-01-01"))
    files = {"hugo.toml": 'title = "x"\n', "content/_index.md": "# hi\n", "layouts": None}
    plan = _plan(_write(tmp_path, files), PORT)
    assert plan["framework"] == "hugo"
    assert plan["install"] is None
    assert plan["run"].startswith(f"hugo server --bind 0.0.0.0 --port {PORT}")


# (14b) config.toml + content/ ama layouts/ ve themes/ yok -> Hugo sayılmaz, None.
def test_precedence_config_toml_content_without_layouts_is_none(tmp_path, no_subprocess):
    files = {"config.toml": 'title = "x"\n', "content/_index.md": "# hi\n"}
    assert _plan(_write(tmp_path, files), PORT) is None


# (16) Boş klasör: istisna yok, None.
def test_precedence_empty_dir_is_none(tmp_path, no_subprocess):
    assert _plan(tmp_path, PORT) is None
