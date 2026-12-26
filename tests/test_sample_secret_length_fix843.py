"""Fix #843: ornek sir, sablonun soyledigi uzunluktan kisaysa rastgele degerle degisir (simonneutert/sinatras-skeleton)."""
import pytest

from backend.api import routes
from backend.services import local_secret

SINATRA = ('# Generate a secure secret with: ruby -e "puts SecureRandom.hex(64)"\n#\n'
           "SESSION_SECRET=your_very_long_random_secret_here_at_least_64_characters_long\nRACK_ENV=development\n")


def test_short_sample_is_replaced_in_the_copied_env(tmp_path):
    (tmp_path / ".env.example").write_text(SINATRA, encoding="utf-8")
    logs = []
    routes._sync_env_vars_to_files([tmp_path], {}, log_cb=logs.append, repo_root=tmp_path)
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    value = text.split("SESSION_SECRET=")[1].splitlines()[0]
    assert len(value) == 64 and "your_" not in value and "RACK_ENV=development" in text
    assert "SESSION_SECRET" in " ".join(logs) and value not in " ".join(logs)


def test_length_in_the_comment_above(tmp_path):
    text, names = local_secret.lengthen_samples("# minimum 32 characters\nexport JWT_SECRET=\"changeme\"\n", tmp_path)
    assert names == ["JWT_SECRET"] and len(text.split("JWT_SECRET=")[1].strip()) == 32


@pytest.mark.parametrize("text", [
    "SESSION_SECRET=short\n",
    "SESSION_SECRET=\n",
    "# at least 8 items\nSESSION_SECRET=short\n",
    "STRIPE_SECRET_KEY=at_least_32_characters\n",
    "ENCRYPTION_KEY=at_least_32_characters\n",
    "DB_PASSWORD=at_least_32_characters\n",
    "# at least 16 characters\nJWT_SECRET=0123456789abcdef0123\n",
    "SESSION_SECRET=${OTHER_at_least_64_characters}\n",
])
def test_other_values_stay(tmp_path, text):
    assert local_secret.lengthen_samples(text, tmp_path / "skeleton") == (text, [])
