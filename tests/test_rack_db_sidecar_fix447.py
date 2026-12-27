"""Fix #447: Rails olmayan Ruby uygulamasinin config/db.yml.sample'i yerel MySQL/PostgreSQL bildiriyorsa atilabilir yan servis."""
from backend.services import polyglot, rack_db_sidecar, sidecars

# metaflop/metaflop-www config/db.yml.sample
SAMPLE = """db:
  development:
    adapter: mysql2
    encoding: utf8
    host: localhost
    username: user
    password: pw
    database: metaflop_development

  production:
    adapter: mysql2
    host: localhost
    username: user
    password: pw
    database: metaflop_production
"""


def _repo(root, sample=SAMPLE, gemfile='gem "sinatra"\ngem "mysql2"\n', **files):
    for name, text in {"Gemfile": gemfile, "config.ru": "run App", "config/db.yml.sample": sample,
                       "Rakefile": "task 'db:migrate', [:version] do |t, args|\nend\n", **files}.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_metaflop_gets_mysql_with_its_own_sample_login(tmp_path):
    (svc,) = sidecars.infra_services(_repo(tmp_path))
    assert svc["image"].startswith("mariadb:") and svc["port_pairs"] == [(3306, 3306)]
    assert {"MARIADB_DATABASE=metaflop_development", "MARIADB_USER=user", "MARIADB_PASSWORD=pw"} <= set(svc["env"])


def test_plan_writes_config_over_tcp_and_migrates_first(tmp_path):
    run = polyglot._plan(_repo(tmp_path), 8301)["run"]
    copy, migrate = "sed s/localhost/127.0.0.1/ config/db.yml.sample > config/db.yml", "bundle exec rake db:migrate"
    assert run.index(copy) < run.index(migrate) < run.index("rackup")
    assert '"' not in run and "$" not in run


def test_user_edited_config_is_kept(tmp_path):
    repo = _repo(tmp_path, **{"config/db.yml": SAMPLE.replace("password: pw", "password: mine")})
    assert "sed" not in polyglot._plan(repo, 8301)["run"]
    assert "MARIADB_PASSWORD=mine" in sidecars.infra_services(repo)[0]["env"]


def test_remote_host_other_adapter_and_rails_are_left_alone(tmp_path):
    assert rack_db_sidecar.service(_repo(tmp_path / "a", SAMPLE.replace("localhost", "db.example.com"))) is None
    assert rack_db_sidecar.service(_repo(tmp_path / "b", SAMPLE.replace("mysql2", "sqlite3"))) is None
    assert rack_db_sidecar.service(_repo(tmp_path / "c", gemfile='gem "rails"\n')) is None
    assert rack_db_sidecar.service(_repo(tmp_path / "d", SAMPLE.replace("password: pw", "password: 'a b;$x'"))) is None
