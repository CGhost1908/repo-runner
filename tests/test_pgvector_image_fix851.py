"""Fix #851: `extension "vector" is not available` (openstax/openstax-cms e056811)."""
import subprocess

import pytest

from backend.services import pgvector_image as pv


def _repo(tmp_path, name, text):
    (tmp_path / name).write_text(text, encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


@pytest.mark.parametrize("name, text", [
    ("0001_initial.py", "operations = [VectorExtension()]"), ("1.sql", 'CREATE EXTENSION IF NOT EXISTS "vector";'),
    ("1.sql", "create extension vector;"), ("schema.rb", 'enable_extension "vector"'), ("schema.prisma", "extensions = [pg_trgm, vector]")])
def test_plain_postgres_becomes_the_same_major_with_vector(tmp_path, name, text):
    given = [{"name": "db", "image": "postgres:16-alpine", "env": ["A=1"]}, {"name": "r", "image": "redis:7"}]
    out = pv.follow(_repo(tmp_path, name, text), given)
    assert out == [{"name": "db", "image": "pgvector/pgvector:pg16", "env": ["A=1"]}, {"name": "r", "image": "redis:7"}]
    assert given[0]["image"] == "postgres:16-alpine"


@pytest.mark.parametrize("name, text", [("README.md", "CREATE EXTENSION vector"), ("1.sql", "create extension vectorscale"), ("a.py", "vector = 1")])
def test_repos_that_do_not_install_it_keep_their_image(tmp_path, name, text):
    services = [{"name": "db", "image": "postgres:16"}]
    assert pv.follow(_repo(tmp_path, name, text), services) is services


@pytest.mark.parametrize("image, expected", [
    ("postgres", "pgvector/pgvector:pg16"), ("postgres:latest", "pgvector/pgvector:pg16"), ("postgres:17.2", "pgvector/pgvector:pg17"),
    ("postgres:9.6", "postgres:9.6"), ("postgis/postgis:16-3.4", "postgis/postgis:16-3.4"), ("bitnami/postgres:16", "bitnami/postgres:16"),
    ("pgvector/pgvector:pg15", "pgvector/pgvector:pg15")])
def test_only_official_published_majors_are_replaced(image, expected):
    assert pv._with_vector(image) == expected
