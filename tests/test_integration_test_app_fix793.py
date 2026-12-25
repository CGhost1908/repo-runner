"""Fix #793: kitaplik deposunun `integration/` altindaki test uygulamasi depo uygulamasi sayilmaz.

Dosyalar golevelup/nestjs'ten (a76bebd: `integration/rabbitmq` baslatildi, sabit `listen(3000)`, port_never_opened, 598 sn).
"""
import json

import pytest

from backend.services.detector import StackDetector
from backend.services.detector_node import workspace_app_package

ROOT = {"name": "root", "private": True, "dependencies": {"@nestjs/core": "^12.1.0"},
        "scripts": {"build": " lerna run build --ignore rabbitmq-integration", "test": "jest", "test:integration": "jest --config ./jest-e2e.json"}}
LIB = {"name": "@golevelup/nestjs-rabbitmq", "version": "9.3.0", "main": "lib/index.js", "files": ["lib"],
       "scripts": {"build": "tsc --build tsconfig.build.json"}}
APP = {"name": "rabbitmq-integration", "description": "RabbitMQ integration project", "private": True,
       "scripts": {"start": "tsx src/main.ts", "start:dev": "nodemon", "test:e2e": "jest --config ../../jest-e2e.json"},
       "devDependencies": {"@golevelup/nestjs-rabbitmq": "workspace:^", "tsx": "^4.23.15", "nodemon": "3.1.14"}}


@pytest.fixture
def repo(tmp_path):
    def build(app=APP, lib=LIB, folder="integration/rabbitmq", extra=None):
        for name, data in {"": ROOT, "packages/rabbitmq": lib, folder: app, **(extra or {})}.items():
            (tmp_path / name).mkdir(parents=True, exist_ok=True)
            (tmp_path / name / "package.json").write_text(json.dumps(data), encoding="utf-8")
        (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - packages/*\n  - integration/*\n  - integrations/*\n  - apps/*\n",
                                                      encoding="utf-8")
        return tmp_path
    return build


def test_library_collection_is_out_of_scope(repo):
    info = StackDetector().analyze(repo(), 8301)
    assert info.framework == "library" and not info.services and not info.run_command


@pytest.mark.parametrize("change", [
    {"app": {**APP, "private": False}},                                # yayimlanan paket
    {"app": {**APP, "devDependencies": {"tsx": "^4"}}},                # depodaki kitapligi denemiyor
    {"lib": {**LIB, "private": True}},                                 # depo kitaplik yayimlamiyor: ic paketli uygulama
    {"folder": "integrations/rabbitmq"},                               # urun entegrasyonu klasoru
])
def test_anything_short_of_the_full_evidence_stays_an_app(repo, change):
    root = repo(**change)
    assert workspace_app_package(root) == root / change.get("folder", "integration/rabbitmq") / "package.json"


def test_a_real_app_next_to_it_is_still_chosen(repo):
    root = repo(extra={"apps/web": {"name": "web", "scripts": {"dev": "next dev"}, "dependencies": {"next": "15"}}})
    assert workspace_app_package(root) == root / "apps/web/package.json"
