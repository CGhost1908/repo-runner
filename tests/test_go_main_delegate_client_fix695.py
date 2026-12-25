"""Fix #695: coklu cmd/ altinda HTTP istemcisi olan arac degil, dinleyen pakete devreden main secilir (opennavo/OpenNavo apps/server)."""
from pathlib import Path

from backend.services.polyglot import _go_main_target, _go_pkg_score

MOD = "github.com/opennavo/opennavo/server"
# apps/server/cmd/api/main.go, aynen
API = f'package main\n\nimport "{MOD}/internal/cli/api"\n\nfunc main() {{ api.Main() }}\n'
SEED = f'package main\n\nimport "{MOD}/internal/cli/seedcmd"\n\nfunc main() {{ seedcmd.Main() }}\n'
# apps/server/cmd/desktop-verify/main.go'nun import ve istemci satirlari
VERIFY = f'''package main

import (
	"context"
	"net/http"
	"time"

	"{MOD}/internal/service/desktop"
)

func main() {{
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, objects.URL(key), nil)
	response, err := (&http.Client{{Timeout: 10 * time.Second}}).Do(request)
	if response.StatusCode != http.StatusOK {{
	}}
}}
'''
LISTENS = 'package api\n\nimport "net/http"\n\nfunc Main() {\n\tsrv := &http.Server{Addr: ":8080"}\n\t_ = srv.ListenAndServe()\n}\n'


def _repo(root: Path, files: dict[str, str]) -> Path:
    for rel, text in {"go.mod": f"module {MOD}\n\ngo 1.27.5\n", **files}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def test_delegating_api_main_beats_http_client_tool(tmp_path):
    repo = _repo(tmp_path, {
        "cmd/api/main.go": API, "cmd/desktop-verify/main.go": VERIFY, "cmd/seed/main.go": SEED,
        "internal/cli/api/api.go": LISTENS, "internal/cli/seedcmd/seed.go": "package seedcmd\n\nfunc Main() {}\n"})
    assert _go_main_target(repo) == "./cmd/api"


def test_http_client_only_is_a_weak_signal(tmp_path):
    repo = _repo(tmp_path, {"cmd/desktop-verify/main.go": VERIFY})
    assert _go_pkg_score(repo / "cmd/desktop-verify", MOD) == 1


def test_delegate_whatever_its_name_is_recognised_by_the_listening_package(tmp_path):
    repo = _repo(tmp_path, {
        "cmd/alpha/main.go": SEED, "cmd/zulu/main.go": API,
        "internal/cli/api/api.go": LISTENS, "internal/cli/seedcmd/seed.go": "package seedcmd\n\nfunc Main() {}\n"})
    assert _go_main_target(repo) == "./cmd/zulu"


def test_listener_only_in_a_test_file_does_not_count(tmp_path):
    repo = _repo(tmp_path, {"cmd/zulu/main.go": API, "internal/cli/api/api_test.go": LISTENS})
    assert _go_pkg_score(repo / "cmd/zulu", MOD) == 0


def test_server_that_also_calls_out_keeps_its_signal(tmp_path):
    both = VERIFY.replace("func main() {", 'func main() {\n\thttp.HandleFunc("/", home)\n\thttp.ListenAndServe(":80", nil)')
    repo = _repo(tmp_path, {"cmd/zulu/main.go": both})
    assert _go_pkg_score(repo / "cmd/zulu", MOD) == 4


def test_handler_type_without_listen_keeps_its_signal(tmp_path):
    code = VERIFY.replace("func main() {", "func home(w http.ResponseWriter, r *http.Request) {}\n\nfunc main() {")
    repo = _repo(tmp_path, {"cmd/zulu/main.go": code})
    assert _go_pkg_score(repo / "cmd/zulu", MOD) == 4
