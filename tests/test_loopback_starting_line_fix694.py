"""Fix #694: `server starting on http://localhost:P` satiri da yalniz loopback dinleyen sunucuyu bildirir (Fix #233 yonlendirmesi).

ehabterra/apispec cmd/apidiag/main.go: varsayilan `-host localhost`, `log.Printf("... API Diagram server starting on http://%s")`."""
import pytest

from backend.services.loopback_forward import loopback_ports_from_log_line


@pytest.mark.parametrize("line,ports", [
    ("2026/12/25 10:00:00 \U0001f680 API Diagram server starting on http://localhost:8080", {8080}),
    ("Starting at http://127.0.0.1:3000", {3000}),
    ("server starting on http://0.0.0.0:8080", set()),
    ("Starting connection to localhost:5432", set()),
    ("starting on worker, api http://localhost:9000", set()),
])
def test_starting_line_counts_only_with_its_own_url(line, ports):
    assert loopback_ports_from_log_line(line) == ports
