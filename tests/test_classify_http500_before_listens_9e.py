"""Madde 9e: kosucunun 'ayakta ama HTTP 500' son satiri, onceki 'Server running on [http://0.0.0.0:N]' satirina
ragmen server_error_5xx olarak siniflanir (statamic/panel/project-real-estate)."""
from tools.trials.classify import classify_log

_HTTP500 = ("[ERROR] Sunucu :8301 portunda ayakta ama isteklere HTTP 500 donuyor: uygulama hatasi. / "
            "The server is up on :8301 but answers HTTP 500: application error.")


def test_http500_wins_over_earlier_server_running_line():
    lines = ["INFO  Server running on [http://0.0.0.0:8301].", "GET / ~ 1s", _HTTP500]
    assert classify_log(lines, "start") == "server_error_5xx"


def test_listens_elsewhere_still_used_without_http500():
    lines = ["INFO  Server running on [http://0.0.0.0:8301].", "[ERROR] 300 sn ek beklemeye ragmen :8301 yanit vermedi."]
    assert classify_log(lines, "start") == "listens_elsewhere"


def test_more_specific_db_cause_still_first():
    lines = ["SQLSTATE[HY000] [2002] Connection refused", _HTTP500]
    assert classify_log(lines, "start") == "db_unreachable"


def test_plain_http500_unchanged():
    assert classify_log([_HTTP500], "start") == "server_error_5xx"
