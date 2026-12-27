"""Fix #901: uygulama kendi adresini kodda sabit yerel porta kuruyorsa (Rails development.rb) ana makine portu o olur.

Kanit: lylo/pagecord koku 302 -> http://localhost:3000/, kosu 8308 (config/environments/development.rb: default_url_options).
Ag yok, surec yok: dosyalar tmp_path'te, port boslugu sahte.
"""
import re

import pytest

from backend.services import own_address_port as oap
from backend.services.detector import StackDetector

RUN, FIXED = 8308, 3000   # yalniz testte: kosu portu ve depo dosyasina yazilan port


def _repo(tmp_path, dev_rb):
    (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\ngem "rails", "~> 8.0"\n', encoding="utf-8")
    env = tmp_path / "config" / "environments"
    env.mkdir(parents=True)
    if dev_rb is not None:
        (env / "development.rb").write_text(dev_rb, encoding="utf-8")
    return tmp_path


def _wrap(body):
    return f"Rails.application.configure do\n  config.cache_classes = false\n{body}\nend\n"


# lylo/pagecord development.rb: yerel degisken, case dallari, config.action_controller'a baglanir; action_mailer satiri ayri
PAGECORD = _wrap('''  case app_domain
  when nil, "localhost"
    default_url_options = { host: "localhost", port: "3000", protocol: "http" }
  when "lvh.me"
    default_url_options = { host: "lvh.me", port: "3000", protocol: "http" }
  else
    default_url_options = { host: app_domain, protocol: "https" }
  end
  config.action_controller.default_url_options = default_url_options
  config.action_mailer.default_url_options = { host: "localhost", port: 3000 }''')


def _run(tmp_path, free=True, busy=()):
    logs = []
    port = oap.choose(tmp_path, RUN, lambda p: not free, busy, logs.append)
    return port, logs, StackDetector().analyze(tmp_path, port=port).run_command


def test_pagecord_pattern_free_port_is_chosen_and_command_consistent(tmp_path):
    port, logs, cmd = _run(_repo(tmp_path, PAGECORD))
    assert port == FIXED
    assert f"-p {FIXED}:{FIXED}" in cmd and f"rails server -b 0.0.0.0 -p {FIXED}" in cmd and str(RUN) not in cmd
    assert len(logs) == 1 and "[PORT]" in logs[0]


def test_busy_port_keeps_default_and_logs_one_line(tmp_path):
    repo = _repo(tmp_path, PAGECORD)
    for kw in ({"free": False}, {"busy": [FIXED]}):
        port, logs, cmd = _run(repo, **kw)
        assert port == RUN and cmd == StackDetector().analyze(repo, port=RUN).run_command
        assert logs == [f"[PORT] uygulama kendi adresini :{FIXED}'ye sabitliyor; {FIXED} dolu, varsayılan port"]


@pytest.mark.parametrize("body", [
    '  routes.default_url_options = { host: "localhost", port: ENV.fetch("PORT", 3000) }',
    '  routes.default_url_options = { host: "localhost", port: Integer(ENV["PORT"]) }',
    '  routes.default_url_options = { host: "localhost", port: ENV["PORT"] }',
    '  routes.default_url_options = { host: "localhost", port: 3000 + offset }',
    '  routes.default_url_options = { host: ENV["HOST"], port: 3000 }',
    '  routes.default_url_options = { host: "app.example.com", port: 3000 }',
    '  routes.default_url_options = { host: "localhost" }',
    '  # routes.default_url_options = { host: "localhost", port: 3000 }',
    '  routes.default_url_options = { host: "localhost", port: 3000 }\n  config.action_controller.default_url_options = { host: "localhost", port: 3001 }',
    '  config.action_mailer.default_url_options = { host: "localhost", port: 3000 }',   # Rails 7.1+ uretec varsayilani: tek basina sinyal degil
    '  default_url_options = { host: "localhost", port: 3000 }',                        # baglanmamis yerel degisken
    '  routes.default_url_options = { host: "localhost", port: 3000 }\n  config.action_controller.default_url_options = { host: "localhost", port: ENV["P"] }',
])
def test_variable_or_foreign_port_is_no_signal(tmp_path, body):
    repo = _repo(tmp_path, _wrap(body))
    assert oap.fixed_port(repo) is None
    port, logs, cmd = _run(repo)
    assert port == RUN and logs == [] and cmd == StackDetector().analyze(repo, port=RUN).run_command


def test_hash_rocket_and_loopback_ip_are_read(tmp_path):
    repo = _repo(tmp_path, _wrap('  config.action_controller.default_url_options = { :host => "127.0.0.1", :port => 4100 }'))
    assert oap.fixed_port(repo) == 4100


@pytest.mark.parametrize("dev_rb", [None, _wrap("  config.cache_classes = false")])
def test_no_signal_command_is_identical(tmp_path, dev_rb):
    repo = _repo(tmp_path, dev_rb)
    port, logs, cmd = _run(repo)
    assert (port, logs) == (RUN, []) and cmd == StackDetector().analyze(repo, port=RUN).run_command


def test_same_port_as_the_run_is_untouched(tmp_path):
    assert oap.choose(_repo(tmp_path, PAGECORD), FIXED, lambda p: True, (), None) == FIXED


def test_protected_port_is_never_taken(tmp_path):
    repo = _repo(tmp_path, _wrap('  routes.default_url_options = { host: "localhost", port: 7000 }'))
    logs = []
    assert oap.choose(repo, RUN, lambda p: False, (), logs.append) == RUN and "dolu" in logs[0]


# Rails regresyonlari: rokapi / best-practices-badge / moneygun / manyfold desenleri (sabit port yok) degismez
@pytest.mark.parametrize("dev_rb", [
    _wrap("  config.action_mailer.default_url_options = { host: 'localhost', port: 3000 }"),   # rokapi/uretec varsayilani (kok 302 -> ayni porta)
    _wrap("  config.action_mailer.default_url_options = { host: \"localhost\", port: 3000 }"),                  # best-practices-badge
    _wrap("  config.hosts.clear"),                                                                             # moneygun
    None,                                                                                                      # manyfold
])
def test_rails_regressions_unchanged(tmp_path, dev_rb):
    repo = _repo(tmp_path, dev_rb)
    port, logs, cmd = _run(repo)
    assert port == RUN and logs == [] and re.search(rf"rails server -b 0\.0\.0\.0 -p {RUN}\b", cmd)


def test_module_has_no_repo_specific_literals():
    src = open(oap.__file__, encoding="utf-8").read().lower()
    assert "pagecord" not in src.split('"""', 2)[2] and "3000" not in src.split('"""', 2)[2]
