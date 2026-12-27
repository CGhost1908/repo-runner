"""Fix #883: baslangic betigi imajin actigi hesaplarla catismaz (go-eagle/eagle 76138dd)."""
import io
import tarfile

import pytest

from backend.services.compose_details import tar_bytes
from backend.services.mysql_init_accounts import align

TARGET = "/docker-entrypoint-initdb.d/init.sql"
ENV = {"MYSQL_ROOT_PASSWORD": "123456", "MYSQL_USER": "test_user", "MYSQL_PASSWORD": "pw"}


@pytest.mark.parametrize("line, expected", [
    ("ALTER USER 'root'@'%' IDENTIFIED WITH mysql_native_password BY 'root';",
     "ALTER USER 'root'@'%' IDENTIFIED WITH mysql_native_password BY '123456';"),
    ("GRANT ALL ON *.* to root@'%' IDENTIFIED BY 'root';", "GRANT ALL ON *.* to root@'%' IDENTIFIED BY '123456';"),
    ("CREATE USER 'test_user'@'%' IDENTIFIED BY 'x';", "CREATE USER IF NOT EXISTS 'test_user'@'%' IDENTIFIED BY 'pw';"),
    ("create user test_user;", "create user IF NOT EXISTS test_user;")])
def test_accounts_of_the_image_are_aligned(line, expected):
    assert align(TARGET, line.encode(), ENV).decode() == expected


@pytest.mark.parametrize("line", [
    "CREATE USER 'other'@'%' IDENTIFIED BY 'x';", "CREATE USER IF NOT EXISTS 'test_user'@'%';", "GRANT ALL ON a.* TO 'groot'@'%' IDENTIFIED BY 'x';",
    "CREATE USER 'test_user2'@'%' IDENTIFIED BY 'x';", "INSERT INTO t VALUES ('root', '用户');"])
def test_everything_else_is_untouched(line):
    assert align(TARGET, line.encode(), ENV) == line.encode()


def test_only_init_sql_and_only_with_account_env(tmp_path):
    sql = b"ALTER USER 'root'@'%' IDENTIFIED BY 'root';"
    assert align("/etc/mysql/x.sql", sql, ENV) == sql and align(TARGET, sql, {"POSTGRES_PASSWORD": "x"}) == sql


def test_archive_holds_the_aligned_copy_and_the_repo_file_stays(tmp_path):
    source = tmp_path / "init.sql"
    source.write_bytes(b"CREATE USER 'test_user'@'%';")
    with tarfile.open(fileobj=io.BytesIO(tar_bytes([(source, TARGET)], ENV))) as tar:
        assert b"IF NOT EXISTS" in tar.extractfile(TARGET.lstrip("/")).read()
    assert b"IF NOT" not in source.read_bytes()
