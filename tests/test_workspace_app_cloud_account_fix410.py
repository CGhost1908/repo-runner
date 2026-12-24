"""Fix #410: esit workspace uygulama adaylarinda Google Cloud hesabi isteyen sona kalir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.detector_node import workspace_app_package


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _golevelup(root: Path, rabbit: bool = True) -> None:
    _w(root / "package.json", {"name": "root", "private": True, "scripts": {"build": "lerna run build", "test": "jest"},
                               "dependencies": {"@nestjs/core": "^12.1.0"}})
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n  - 'integration/*'\n")
    _w(root / "pnpm-lock.yaml", "packages:\n\n  '@nestjs/cli@12.0.8':\n")
    _w(root / "integration/google-cloud-pubsub/package.json", {
        "name": "@integration/google-cloud-pubsub", "scripts": {"start": "nest start"},
        "devDependencies": {"@google-cloud/pubsub": "^5.3.0", "@nestjs/cli": "^12.0.8"}})
    if rabbit:
        _w(root / "integration/rabbitmq/package.json", {
            "name": "rabbitmq-integration", "scripts": {"start": "tsx src/main.ts"},
            "devDependencies": {"amqplib": "^0.10.9", "tsx": "^4.23.15"}})


def test_app_without_cloud_account_is_preferred(tmp_path):
    _golevelup(tmp_path)
    svc = StackDetector().analyze(tmp_path, 8308).services[0]
    assert svc["working_dir"] == "integration/rabbitmq" and svc["run_command"].endswith("pnpm start")


def test_only_candidate_is_still_selected(tmp_path):
    _golevelup(tmp_path, rabbit=False)
    assert workspace_app_package(tmp_path).parent.name == "google-cloud-pubsub"


def test_web_app_with_cloud_client_still_beats_a_plain_worker(tmp_path):
    _golevelup(tmp_path)
    _w(tmp_path / "apps/web/package.json", {"name": "web", "scripts": {"dev": "next dev"},
                                            "dependencies": {"next": "16", "@google-cloud/storage": "^7"}})
    assert workspace_app_package(tmp_path).parent.name == "web"
