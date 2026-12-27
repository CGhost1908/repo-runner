"""Fix #323: cok servisli kosuda arka uc cikti/hic dinlemediyse, yalniz on yuz dev sunucusunun yaniti basari degil
(exa-studio/ApiVault: Django DB_ENGINE hatasiyla cikti, Vite portu 5173 yerine 24678'de yanit verdi). Ag/surec yok."""
from backend.api.routes import _backend_down_behind_frontend as down
from tools.trials.classify import classify_log, superclass

LINE = ("[ERROR] Backend service exited or never listened; a frontend dev server answering alone is not a success. "
        "/ Arka uç çıktı ya da hiç dinlemedi; yalnız ön yüzün yanıtı başarı sayılmaz.")


def test_backend_exited_and_vite_answered_is_fail():
    assert down([("backend", False), ("frontend", True)]) is True


def test_frontend_only_is_unchanged():
    assert down([("frontend", True)]) is False
    assert down([("frontend", False)]) is False


def test_healthy_backend_and_vite_is_success():
    assert down([("backend", True), ("frontend", True)]) is False
    assert down([("backend", True), ("frontend", False)]) is False  # onceden de basari (kismi); degismez


def test_no_frontend_or_no_backend_unchanged():
    assert down([("backend", False), ("worker", True)]) is False
    assert down([("backend", False)]) is False
    assert down([]) is False


def test_one_healthy_backend_among_several_unchanged():
    assert down([("backend", False), ("backend", True), ("frontend", True)]) is False


def test_class_is_explicit_and_specific_error_wins():
    assert classify_log(["[FRONTEND :5173] ok", LINE], "start") == "backend_exited"
    assert superclass("backend_exited") == "arac_siniri"
    django = ["[BACKEND :8308] KeyError: 'DB_ENGINE'",
              "[BACKEND :8308] django.core.exceptions.ImproperlyConfigured: Set the DB_ENGINE environment variable", LINE]
    assert classify_log(django, "start") == "missing_env_or_secret"
