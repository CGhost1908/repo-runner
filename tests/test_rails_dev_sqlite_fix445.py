"""Fix #445: adaptorun ortak varsayilani PostgreSQL ama `development` blogu SQLite ise sunucudan once db:prepare."""
import pytest

from backend.services.polyglot import _dev_block_is_sqlite, _plan

# manyfold3d/manyfold config/database.yml (kisaltilmis)
MANYFOLD = """env: &env
  adapter: <%= ENV.fetch("DATABASE_ADAPTER", "postgresql") %>
  host: <%= ENV.fetch("DATABASE_HOST", nil) %>

development:
  <<: *env
  adapter: sqlite3
  database: db/development.sqlite3

test:
  <<: *env
  adapter: sqlite3

production:
  <<: *env
"""


@pytest.mark.parametrize("text,prepared", [
    (MANYFOLD, True),
    (MANYFOLD.replace("development:\n  <<: *env\n  adapter: sqlite3", "development:\n  <<: *env"), False),
    ("development:\n  adapter: sqlite3\nproduction:\n  adapter: postgresql\n", True),
])
def test_development_block_decides(tmp_path, text, prepared):
    (tmp_path / "Gemfile").write_text('gem "rails"\n', encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "database.yml").write_text(text, encoding="utf-8")
    assert ("rails db:prepare" in _plan(tmp_path, 3000)["run"]) is prepared


def test_mixed_development_databases_are_not_sqlite():
    assert not _dev_block_is_sqlite("development:\n  primary:\n    adapter: sqlite3\n  queue:\n    adapter: postgresql\n")
