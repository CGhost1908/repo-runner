"""Tests for EnvScanMixin (backend/services/detector_env.py)."""
from backend.services.detector import StackDetector
from backend.services.detector_env import _parse_env_value


def test_env_example_reads_keys_and_default_values(tmp_path):
    (tmp_path / ".env.example").write_text(
        "# App config\n"
        "APP_NAME=repo_runner\n"
        'DATABASE_URL="postgresql://localhost:5432/app"\n'
        "export REDIS_URL=redis://localhost:6379/0 # inline comment\n",
        encoding="utf-8",
    )

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["APP_NAME"]["default_value"] == "repo_runner"
    assert vars_by_key["APP_NAME"]["is_empty"] is False
    assert vars_by_key["APP_NAME"]["source"] == ".env.example"
    assert vars_by_key["DATABASE_URL"]["default_value"] == "postgresql://localhost:5432/app"
    assert vars_by_key["REDIS_URL"]["default_value"] == "redis://localhost:6379/0"


def test_placeholder_values_are_normalized_to_empty(tmp_path):
    (tmp_path / ".env.example").write_text(
        "OPENAI_API_KEY=your_key_here\n"
        "STRIPE_SECRET=changeme\n"
        "CUSTOM_TOKEN=\n"
        "REAL_MODEL=llama3.2\n",
        encoding="utf-8",
    )

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    for key in ("OPENAI_API_KEY", "STRIPE_SECRET", "CUSTOM_TOKEN"):
        assert vars_by_key[key]["default_value"] == ""
        assert vars_by_key[key]["is_empty"] is True
    assert vars_by_key["REAL_MODEL"]["default_value"] == "llama3.2"
    assert vars_by_key["REAL_MODEL"]["is_empty"] is False


def test_secret_keys_flagged_correctly(tmp_path):
    (tmp_path / ".env.example").write_text(
        "JWT_SECRET=abc\n"
        "GITHUB_TOKEN=xyz\n"
        "DB_PASSWORD=pass\n"
        "APP_REGION=eu-west-1\n",
        encoding="utf-8",
    )

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["JWT_SECRET"]["is_secret"] is True
    assert vars_by_key["GITHUB_TOKEN"]["is_secret"] is True
    assert vars_by_key["DB_PASSWORD"]["is_secret"] is True
    assert vars_by_key["APP_REGION"]["is_secret"] is False


def test_collects_env_keys_from_python_and_frontend_code(tmp_path):
    # Python scanner requires >=3 chars and an INTERESTING_KEYWORDS match;
    # JS/TS scanner only matches VITE_ / REACT_APP_ / NEXT_PUBLIC_ prefixes (not bare process.env.Z).
    (tmp_path / "app.py").write_text(
        "import os\n"
        "a = os.environ['OPENAI_API_KEY']\n"
        "b = os.getenv('LLM_MODEL', 'gpt-4o')\n",
        encoding="utf-8",
    )
    fe = tmp_path / "src"
    fe.mkdir()
    (fe / "client.ts").write_text(
        "const u = process.env.NEXT_PUBLIC_API_URL;\n"
        "const r = process.env.REACT_APP_AUTH_KEY;\n",
        encoding="utf-8",
    )

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["OPENAI_API_KEY"]["is_empty"] is True
    assert vars_by_key["OPENAI_API_KEY"]["source"] == "app.py"
    assert vars_by_key["LLM_MODEL"]["default_value"] == "gpt-4o"
    assert vars_by_key["LLM_MODEL"]["source"] == "app.py"
    assert vars_by_key["NEXT_PUBLIC_API_URL"]["source"] == "src/client.ts"
    assert vars_by_key["REACT_APP_AUTH_KEY"]["is_secret"] is True


def test_same_key_from_two_sources_registered_once(tmp_path):
    (tmp_path / ".env.example").write_text("OPENAI_API_KEY=your_key_here\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(
        "import os\n"
        "key = os.getenv('OPENAI_API_KEY', 'sk-fallback')\n",
        encoding="utf-8",
    )

    results = StackDetector().scan_env_variables(tmp_path)
    matches = [v for v in results if v["key"] == "OPENAI_API_KEY"]

    assert len(matches) == 1
    # First source (.env.example) is kept, while empty placeholder default is backfilled from code.
    assert matches[0]["source"] == ".env.example"
    assert matches[0]["default_value"] == "sk-fallback"
    assert matches[0]["is_empty"] is False


def test_ancestor_directory_matching_skip_dirs_does_not_skip_env_scan(tmp_path):
    repo = tmp_path / "build" / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "app.py").write_text(
        "import os\n"
        "k = os.environ['OPENAI_API_KEY']\n",
        encoding="utf-8",
    )
    (repo / "src" / "client.ts").write_text(
        "const u = process.env.NEXT_PUBLIC_API_URL;\n",
        encoding="utf-8",
    )

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(repo)}

    assert "OPENAI_API_KEY" in vars_by_key
    assert "NEXT_PUBLIC_API_URL" in vars_by_key


def test_skip_dirs_inside_repo_are_still_skipped_in_env_scan(tmp_path):
    (tmp_path / "app.py").write_text(
        "import os\n"
        "k = os.environ['APP_API_KEY']\n",
        encoding="utf-8",
    )
    for skip in ("node_modules", ".venv", "tests"):
        d = tmp_path / skip
        d.mkdir()
        (d / "ignored.py").write_text(
            f"import os\n"
            f"x = os.environ['IGNORED_{skip.strip('.').upper()}_KEY']\n",
            encoding="utf-8",
        )
        (d / "ignored.ts").write_text(
            f"const u = process.env.NEXT_PUBLIC_IGNORED_{skip.strip('.').upper()}_URL;\n",
            encoding="utf-8",
        )

    keys = {v["key"] for v in StackDetector().scan_env_variables(tmp_path)}

    assert keys == {"APP_API_KEY"}


def test_env_double_quoted_value_preserves_hash(tmp_path):
    (tmp_path / ".env").write_text('DB_PASSWORD="my#secret#123"\n', encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["DB_PASSWORD"]["value"] == "my#secret#123"
    assert vars_by_key["DB_PASSWORD"]["is_empty"] is False


def test_env_example_single_quoted_value_preserves_hash_and_strips_trailing_comment(tmp_path):
    (tmp_path / ".env.example").write_text("APP_COLOR='#ff00aa' # marka rengi\n", encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["APP_COLOR"]["default_value"] == "#ff00aa"
    assert vars_by_key["APP_COLOR"]["is_empty"] is False


def test_env_example_preserves_hash_fragment_in_quoted_url(tmp_path):
    (tmp_path / ".env.example").write_text('CALLBACK_URL="https://example.com/#auth"\n', encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["CALLBACK_URL"]["default_value"] == "https://example.com/#auth"
    assert vars_by_key["CALLBACK_URL"]["is_empty"] is False


def test_unquoted_value_strips_inline_comment(tmp_path):
    (tmp_path / ".env.example").write_text("API_URL=http://localhost:8000 # yerel\n", encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["API_URL"]["default_value"] == "http://localhost:8000"
    assert vars_by_key["API_URL"]["is_empty"] is False


def test_quoted_placeholder_still_marked_empty(tmp_path):
    (tmp_path / ".env.example").write_text('OPENAI_API_KEY="your_api_key_here"\n', encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["OPENAI_API_KEY"]["default_value"] == ""
    assert vars_by_key["OPENAI_API_KEY"]["is_empty"] is True


def test_empty_quoted_value_marked_empty(tmp_path):
    (tmp_path / ".env").write_text('SECRET_TOKEN=""\n', encoding="utf-8")

    vars_by_key = {v["key"]: v for v in StackDetector().scan_env_variables(tmp_path)}

    assert vars_by_key["SECRET_TOKEN"]["value"] == ""
    assert vars_by_key["SECRET_TOKEN"]["is_empty"] is True


def test_parse_env_value_double_quoted_with_hashes():
    assert _parse_env_value('"my#secret#123"') == "my#secret#123"


def test_parse_env_value_single_quoted_with_hashes():
    assert _parse_env_value("'#ff00aa'") == "#ff00aa"


def test_parse_env_value_strips_comment_after_closing_quote():
    assert _parse_env_value('  "val#1" # inline comment') == "val#1"
    assert _parse_env_value("  '#ff00aa' # marka rengi") == "#ff00aa"


def test_parse_env_value_unclosed_quote_strips_leading_quote():
    assert _parse_env_value('"unclosed#value') == "unclosed#value"
    assert _parse_env_value("'unclosed#single") == "unclosed#single"


def test_parse_env_value_empty_and_whitespace():
    assert _parse_env_value("") == ""
    assert _parse_env_value("   ") == ""
    assert _parse_env_value('""') == ""
    assert _parse_env_value("''") == ""


def test_parse_env_value_unquoted_with_inline_comment():
    assert _parse_env_value("http://localhost:8000 # yerel") == "http://localhost:8000"
