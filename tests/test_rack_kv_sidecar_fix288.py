"""Fix #288: Rack (Rails degil) uygulamasi kaynakta Redis/Memcached istemcisi kuruyorsa pod'a yerel yan servis eklenir."""
from backend.services import rack_kv_sidecar, sidecars


def _app(root, gemfile, source, name="app.rb", extra=None):
    (root / "Gemfile").write_text(gemfile, encoding="utf-8")
    (root / name).write_text(source, encoding="utf-8")
    for rel, text in (extra or {}).items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")


def test_sinatra_redis_client_gets_redis_sidecar_and_env_only_when_read(tmp_path):
    _app(tmp_path, "gem 'sinatra'\ngem 'redis', '~> 6.0'\n", "require 'redis'\nREDIS ||= Redis.new(url: ENV['REDIS_URL'])\n")
    infra = sidecars.infra_services(tmp_path)
    assert [(s["image"], s["port_pairs"]) for s in infra] == [("redis:7-alpine", [(6379, 6379)])]
    assert infra[0]["app_env"] == {"REDIS_URL": "redis://127.0.0.1:6379/0"}
    assert infra[0]["env"] == []  # parola yok, deger uydurulmaz


def test_hardcoded_localhost_memcached_gets_sidecar_without_env(tmp_path):
    _app(tmp_path, "gem 'sinatra'\ngem 'dalli'\n", "@dc = Dalli::Client.new('localhost:11211', options)\n", "database.rb")
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == ["memcached:1.6-alpine"] and infra[0]["app_env"] == {}


def test_join_pod_passes_env_without_overriding_explicit_ones(tmp_path):
    _app(tmp_path, "gem 'redis'\n", "Redis.new(url: ENV['REDIS_URL'])\n")
    infra = sidecars.infra_services(tmp_path)
    out = sidecars.join_pod(["docker", "run", "-e", "REDIS_URL=mine", "-p", "3000:3000", "ruby:3", "sh", "-c", "x"], tmp_path, infra)
    assert "REDIS_URL=mine" in out and "REDIS_URL=redis://127.0.0.1:6379/0" not in out


def test_rails_app_is_untouched(tmp_path):
    _app(tmp_path, "gem 'rails'\ngem 'redis'\n", "Redis.new\n")
    assert rack_kv_sidecar.detect(tmp_path) == [] and sidecars.infra_services(tmp_path) == []


def test_gem_without_constructor_or_constructor_without_gem_does_nothing(tmp_path):
    _app(tmp_path, "gem 'redis'\n", "# Redis.new(url: 'x')\nputs 1\n")
    assert rack_kv_sidecar.detect(tmp_path) == []
    _app(tmp_path, "gem 'sinatra'\n", "Redis.new\n")
    assert rack_kv_sidecar.detect(tmp_path) == []


def test_remote_literal_address_or_test_only_source_is_left_alone(tmp_path):
    _app(tmp_path, "gem 'redis'\n", "Redis.new(url: 'redis://cache.internal:6379')\n")
    assert rack_kv_sidecar.detect(tmp_path) == []
    _app(tmp_path, "gem 'redis'\n", "puts 1\n", extra={"spec/helper.rb": "Redis.new\n", "vendor/x.rb": "Redis.new\n"})
    assert rack_kv_sidecar.detect(tmp_path) == []


def test_compose_redis_wins_no_duplicate(tmp_path):
    _app(tmp_path, "gem 'redis'\n", "Redis.new\n")
    (tmp_path / "docker-compose.yml").write_text("services:\n  cache:\n    image: redis:7\n", encoding="utf-8")
    infra = sidecars.infra_services(tmp_path)
    assert [s["image"] for s in infra] == ["redis:7"]
