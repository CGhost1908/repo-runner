"""Fix #412: esit workspace uygulama adaylarinda .env sablonu bos API anahtari isteyen sona kalir."""
import json
from pathlib import Path

import pytest

from backend.services.detector_node import workspace_app_package

# Crossmint/crossmint-sdk apps/auth/nextjs-ssr/.env.example (aynen)
ENV = "NEXT_PUBLIC_CLIENT_CROSSMINT_API_KEY=\nSERVER_CROSSMINT_API_KEY=\nNEXT_PUBLIC_APP_URL=http://localhost:3000"


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _crossmint(root: Path, env: str, payments: bool = True) -> str:
    _w(root / "package.json", {"name": "crossmint-sdk", "private": True, "scripts": {"build": "pnpm turbo build"}})
    _w(root / "pnpm-workspace.yaml", 'packages:\n    - "apps/**/*"\n')
    app = {"scripts": {"dev": "next dev"}, "dependencies": {"next": "15.5.27"}}
    _w(root / "apps/auth/nextjs-ssr/package.json", {"name": "@crossmint/auth-ssr-nextjs-demo", **app})
    _w(root / "apps/auth/nextjs-ssr/.env.example", env)
    if payments:
        _w(root / "apps/payments/nextjs/package.json", {"name": "@crossmint/client-sdk-nextjs-starter", **app})
    return workspace_app_package(root).parent.relative_to(root).as_posix()


def test_app_without_key_template_is_preferred(tmp_path):
    assert _crossmint(tmp_path, ENV) == "apps/payments/nextjs"


@pytest.mark.parametrize("env", ["X_API_KEY=local-dev\nURL=\n", "AUTH_SECRET=\n", "# X_API_KEY=\n"])
def test_sample_value_or_local_secret_does_not_change_order(tmp_path, env):
    assert _crossmint(tmp_path, env) == "apps/auth/nextjs-ssr"


def test_only_candidate_is_still_selected(tmp_path):
    assert _crossmint(tmp_path, ENV, payments=False) == "apps/auth/nextjs-ssr"
