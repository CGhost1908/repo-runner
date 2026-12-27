"""Fix #345: when a sidecar's host port moved, settings that read the port from the environment with the OLD port as
default get the new port as env (openstax-cms: `os.getenv('DATABASE_PORT', '5432')`, pod published :52060).
Offline: tmp_path files only."""
from backend.services import sidecars


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_django_getenv_default_old_port_is_remapped_and_file_untouched(tmp_path):
    src = "DATABASES = {'default': {'HOST': os.getenv('DATABASE_HOST', 'localhost'),\n" \
          "    'PORT': os.getenv('DATABASE_PORT', '5432')}}\n"
    f = _write(tmp_path, "proj/settings/base.py", src)
    env = sidecars.getenv_port_env(tmp_path, {5432: 52060})
    assert env == {"DATABASE_PORT": "52060"}
    assert f.read_text(encoding="utf-8") == src


def test_environ_get_env_helper_node_and_ruby_forms(tmp_path):
    _write(tmp_path, "a/settings.py", "P = os.environ.get('PG_PORT', 5432)\nQ = env('REDIS_PORT', default=6379)\n")
    _write(tmp_path, "b/db.js", "const p = process.env.MYSQL_PORT || 3306;\n")
    _write(tmp_path, "c/database.rb", 'port: ENV.fetch("DB_PORT", 5432)\n')
    env = sidecars.getenv_port_env(tmp_path, {5432: 50001, 6379: 50002, 3306: 50003})
    assert env == {"PG_PORT": "50001", "REDIS_PORT": "50002", "MYSQL_PORT": "50003", "DB_PORT": "50001"}


def test_no_signal_gives_identical_empty_result(tmp_path):
    _write(tmp_path, "settings.py", "P = os.getenv('DATABASE_PORT', '5432')\n")
    assert sidecars.getenv_port_env(tmp_path, {}) == {}                      # nothing moved
    assert sidecars.getenv_port_env(tmp_path, {3306: 50003}) == {}           # other port moved
    _write(tmp_path, "other.py", "P = os.getenv('APP_PORT', '8000')\nQ = os.getenv('NO_DEFAULT')\n")
    assert sidecars.getenv_port_env(tmp_path, {5432: 50001}) == {"DATABASE_PORT": "50001"}


def test_excluded_names_vendored_and_test_dirs_are_skipped(tmp_path):
    _write(tmp_path, "settings.py", "P = os.getenv('DATABASE_PORT', '5432')\n")
    _write(tmp_path, "node_modules/x/i.js", "process.env.VENDOR_PORT || 5432\n")
    _write(tmp_path, "tests/conftest.py", "os.getenv('TEST_PORT', '5432')\n")
    assert sidecars.getenv_port_env(tmp_path, {5432: 50001}, exclude={"DATABASE_PORT"}) == {}
    assert sidecars.getenv_port_env(tmp_path, {5432: 50001}) == {"DATABASE_PORT": "50001"}
