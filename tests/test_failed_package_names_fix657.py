"""Fix #657: uv cozum metnindeki surum numarasi paket adi sayilmaz (Monamoxie/metton-app 3d901e0.log satir 333-360)."""
import pytest

from backend.services import pinned_retry

REAL = """error: No solution found when resolving dependencies
  cause: Because pydantic-core>=2.18.4,<=2.34.1 has no usable wheels and pydantic-core>=2.35.0,<=2.36.0 depends on typing-extensions>=4.13.0, we can conclude that pydantic-core>=2.18.4,<=2.36.0 depends on typing-extensions>=4.13.0.
      And because all of:
          pydantic-core==2.41.3
          pydantic-core==2.43.0
      have no usable wheels and pydantic-core==2.44.0 was yanked (reason: incomplete wheels), we can conclude that
      And because pydantic-core==2.50.3 has no wheels with a matching platform tag (e.g., `win_amd64`), we can conclude that
hint: Wheels are required for `pydantic-core` because building from source is disabled for `pydantic-core` (i.e., with `--no-build-package pydantic-core`)"""


def test_real_uv_text_names_only_the_package():
    assert pinned_retry.failed_packages(REAL) == ["pydantic-core"]


def test_long_constraint_lists_do_not_hang():
    """Ilk yazilan desen bu metinde ustel suruyordu."""
    assert pinned_retry.failed_packages("foo>=1" + ",!=1.0" * 2000 + " ") == []


def test_long_constraint_lists_do_not_hang():
    """Ilk yazilan desen bu metinde ustel suruyordu."""
    assert pinned_retry.failed_packages("foo>=1" + ",!=1.0" * 2000 + " ") == []


@pytest.mark.parametrize(("text", "names"), [
    ("Because pymongo[srv]>=3.12.0,<4 has no usable wheels", ["pymongo"]),
    ("Because numba>=0.50,\n    <=0.60 has no usable\n    wheels", ["numba"]),
    ("we conclude that 2.34.1 has no usable wheels", []),
    ("Because foo>2.0.0rc1 , 2.0.0rc1 has no wheels", []),
    ("Because 2captcha-python==1.0 has no usable wheels", ["2captcha-python"]),
    ("ERROR: Failed building wheel for py3dns", ["py3dns"]),
], ids=["ek-ve-aralik", "satira-bolunmus", "yalin-surum", "on-surum", "rakamla-baslayan-ad", "pip"])
def test_versions_are_not_names(text, names):
    assert pinned_retry.failed_packages(text) == names
