"""Fix #613: uygulama kendi disaridan gorunen adresini istiyorsa kosunun gercek yerel adresi verilir (agsiz)."""
from backend.services import named_env_retry, own_address

# iloveitaly/python-starter-template gunlugu, satir 1508 ([BACKEND] oneki haric)
STARTER = 'environs.exceptions.EnvNotSetError: Environment variable "BASE_URL" not set'
# rim-platform/rim-server rim_server/src/config.rs:837 iletisi (kaynaktan; gunlukte henuz gorulmedi)
RIM = ("RIM_SERVER_HOST=0.0.0.0 accepts connections from other machines: set RIM_KEY_LOGIN_AUDIENCES or RIM_PUBLIC_BASE_URL "
       "to the host[:port] clients reach this server at")


def test_named_env_retry_gives_the_real_local_address(tmp_path):
    repo = tmp_path / "python-starter-template"
    repo.mkdir()
    run = {"port": 8308}
    assert named_env_retry.plan(run, [STARTER], repo, repo, False)[0] == {"BASE_URL": "http://localhost:8308"}
    assert named_env_retry.plan(run, [STARTER], repo, repo, False) is None


def test_project_prefixed_name_and_foreign_names(tmp_path):
    repo = tmp_path / "rim-server"
    repo.mkdir()
    assert named_env_retry.plan({"port": 8301}, [RIM], repo, repo, True)[0] == {"RIM_PUBLIC_BASE_URL": "http://localhost:8301"}
    names = ["OPENAI_BASE_URL", "KEYCLOAK_PUBLIC_URL", "DATABASE_URL", "API_BASE_URL", "BACKEND_URL"]
    assert own_address.values(names, repo, 8301) == {} and own_address.values(["BASE_URL"], repo, None) == {}


def test_value_written_in_the_repo_still_wins(tmp_path):
    (tmp_path / ".env.example").write_text("BASE_URL=http://localhost:9000\n", encoding="utf-8")
    assert named_env_retry.plan({"port": 8301}, [STARTER], tmp_path, tmp_path, False)[0] == {"BASE_URL": "http://localhost:9000"}
