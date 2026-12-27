"""Fix #275: pnpm-workspace.yaml "./" (kok) uyesi alt paket taramasini cokertmez (nuxt-hub/core gerilemesi)."""
import json

import pytest

from backend.services import node_pm


@pytest.mark.parametrize("member", ["./", ".", "/mutlak"])
def test_root_member_pattern_is_skipped_and_others_scanned(tmp_path, member):
    (tmp_path / "pnpm-workspace.yaml").write_text(
        f'packages:\n  - "{member}"\n  - "docs/"\n', encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "package.json").write_text(
        json.dumps({"dependencies": {"@nuxt/content": "^3.0.0"}}), encoding="utf-8")

    assert node_pm._package_dirs(tmp_path) == [tmp_path, tmp_path / "docs"]
    assert node_pm.nuxt_content_sqlite_plan(tmp_path, "pnpm") is not None
