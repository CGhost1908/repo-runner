"""Fix #863 (plotwist-app/plotwist): kaynaktaki createEnv sema `SESSION_SECRET` (min 32) ve `NEXT_PUBLIC_API_URL` ister."""
import json

from backend.services import env_schema_own

SCHEMA = """import { createEnv } from '@t3-oss/env-nextjs'
import { z } from 'zod'
export const env = createEnv({
  shared: {},
  server: {
    SESSION_SECRET: z.string().min(32),
  },
  client: {
    NEXT_PUBLIC_API_URL: z.string(),
    NEXT_PUBLIC_TMDB_API_KEY: z.string().optional(),
  },
  runtimeEnv: {},
})
"""


def _repo(root, schema=SCHEMA, backend_env="PORT=3333\nJWT_SECRET=x\n", turbo=True):
    web, api = root / "apps" / "web", root / "apps" / "backend"
    (web / "src").mkdir(parents=True)
    api.mkdir(parents=True)
    (web / "src" / "env.mjs").write_text(schema, encoding="utf-8")
    (web / "package.json").write_text('{"name":"web","scripts":{"dev":"next dev"}}', encoding="utf-8")
    (api / "package.json").write_text(json.dumps({"name": "plotwist-api", "scripts": {"dev": "tsx watch src/main.ts"}}), encoding="utf-8")
    (api / ".env.example").write_text(backend_env, encoding="utf-8")
    (root / "package.json").write_text('{"name":"plotwist","private":true}', encoding="utf-8")
    if turbo:
        (root / "turbo.json").write_text("{}", encoding="utf-8")


def test_own_secret_is_random_and_api_url_is_the_workspace_backend(tmp_path):
    _repo(tmp_path)
    got = env_schema_own.values(tmp_path)
    assert set(got) == {"SESSION_SECRET", "NEXT_PUBLIC_API_URL"}  # TMDB (optional, ucuncu taraf) yok
    assert len(got["SESSION_SECRET"]) >= 32 and got["SESSION_SECRET"] != env_schema_own.values(tmp_path)["SESSION_SECRET"]
    assert got["NEXT_PUBLIC_API_URL"] == "http://localhost:3333"


def test_required_third_party_key_and_external_url_are_never_made_up(tmp_path):
    schema = SCHEMA.replace("NEXT_PUBLIC_TMDB_API_KEY: z.string().optional()", "NEXT_PUBLIC_TMDB_API_KEY: z.string().min(32)\n"
                            "    STRIPE_SECRET_KEY: z.string().min(32)\n    NEXT_PUBLIC_API_URL: z.string()")
    _repo(tmp_path, schema)
    assert set(env_schema_own.values(tmp_path)) == {"SESSION_SECRET", "NEXT_PUBLIC_API_URL"}


def test_no_backend_package_no_port_or_given_value_means_nothing_extra(tmp_path):
    _repo(tmp_path, backend_env="JWT_SECRET=x\n")
    assert set(env_schema_own.values(tmp_path)) == {"SESSION_SECRET"}  # PORT yazili degil: adres uydurulmaz
    assert env_schema_own.values(tmp_path, given=["SESSION_SECRET", "NEXT_PUBLIC_API_URL"]) == {}
    (tmp_path / "apps" / "backend" / ".env.example").write_text("PORT=3333\n", encoding="utf-8")
    (tmp_path / "apps" / "web" / ".env").write_text("SESSION_SECRET=" + "a" * 40 + "\n", encoding="utf-8")
    assert set(env_schema_own.values(tmp_path)) == {"NEXT_PUBLIC_API_URL"}


def test_repo_without_schema_is_untouched(tmp_path):  # Node ve Next depolari: davranis ayni
    (tmp_path / "package.json").write_text('{"name":"x","scripts":{"dev":"next dev"}}', encoding="utf-8")
    (tmp_path / "env.ts").write_text("export const env = { SESSION_SECRET: z.string().min(32) }\n", encoding="utf-8")
    assert env_schema_own.values(tmp_path) == {}  # createEnv( yok
    assert env_schema_own.values(tmp_path / "nowhere") == {}


def test_not_a_workspace_gets_no_api_url(tmp_path):
    _repo(tmp_path, turbo=False)
    assert set(env_schema_own.values(tmp_path)) == {"SESSION_SECRET"}
