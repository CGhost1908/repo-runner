"""Fix #894: kok 404 ise uygulamanin kaynakta bildirdigi rota da sorulur (yalniz kanit; basari olcutu degismez).

Kanit (10cy, leftovers 10cw): clipboardwire (axum /healthz), rim-server (actix /healthz), kuroshiro (Nest @Controller('health')),
series-v2 (Spring actuator, taban yol /catalog-service), nerimity-server (Express satir ici /api/status). Ag yok: sahte `get`.
"""
import httpx

from tools.trials.alt_route import alt_route_evidence, declared_routes


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _site(pages):
    asked = []

    def get(url, **kw):
        asked.append(url)
        code = pages.get(url.split("://", 1)[1])
        if code is None:
            raise httpx.ConnectError("yok")
        return httpx.Response(code)

    return get, asked


def test_declared_route_200_logs_line_and_keeps_root(tmp_path):
    _write(tmp_path, "core/src/server/mod.rs", 'Router::new().route("/sync", get(ws)).route("/healthz", get(healthz))')
    get, asked = _site({"127.0.0.1:8301/healthz": 200})
    roots = {"8301": 404}
    field, lines = alt_route_evidence(str(tmp_path), roots, {8301}, get)
    assert lines == ["[HEALTH] root 404 -> /healthz -> 200"]
    assert field == {"8301": {"route": "/healthz", "status": 200}}
    assert roots == {"8301": 404}  # root_status aynen kalir
    assert asked and all(u.startswith(("http://127.0.0.1:8301/", "https://127.0.0.1:8301/")) for u in asked)


def test_no_declared_route_changes_nothing(tmp_path):
    _write(tmp_path, "src/lib.rs", "pub fn add(a: i32) -> i32 { a }")
    get, asked = _site({})
    assert alt_route_evidence(str(tmp_path), {"8301": 404}, {8301}, get) == ({}, [])
    assert asked == []


def test_root_200_asks_nothing(tmp_path):
    _write(tmp_path, "a.rs", 'x.route("/healthz", get(h))')
    get, asked = _site({"127.0.0.1:8301/healthz": 200})
    assert alt_route_evidence(str(tmp_path), {"8301": 200, "8302": 302}, {8301, 8302}, get) == ({}, [])
    assert asked == []


def test_unpublished_port_and_foreign_host_are_never_asked(tmp_path):
    _write(tmp_path, "a.rs", 'x.route("/healthz", get(h))')
    get, asked = _site({"127.0.0.1:8301/healthz": 200})
    alt_route_evidence(str(tmp_path), {"8301": 404, "3000": 404}, {8301}, get)
    assert asked and all("127.0.0.1:8301" in u for u in asked)
    assert not any("localhost" in u or ":3000" in u for u in asked)


def test_route_missing_logs_the_code(tmp_path):
    _write(tmp_path, "a.rs", 'x.route("/healthz", get(h))')
    get, _ = _site({"127.0.0.1:8301/healthz": 404})
    field, lines = alt_route_evidence(str(tmp_path), {"8301": 404}, {8301}, get)
    assert lines == ["[HEALTH] root 404 -> /healthz -> 404"] and field["8301"]["status"] == 404


def test_tls_only_server_falls_back_to_https(tmp_path):
    _write(tmp_path, "a.rs", 'x.route("/healthz", get(h))')
    get, _ = _site({"127.0.0.1:8301/healthz": 200})
    asked_https = []

    def tls_get(url, **kw):
        if url.startswith("http://"):
            raise httpx.ReadError("tls")
        asked_https.append(url)
        return get(url, **kw)

    _, lines = alt_route_evidence(str(tmp_path), {"8301": 404}, {8301}, tls_get)
    assert lines == ["[HEALTH] root 404 -> /healthz -> 200"] and asked_https


def test_spring_actuator_uses_base_path(tmp_path):
    _write(tmp_path, "catalog/pom.xml", "<artifactId>spring-boot-starter-actuator</artifactId>")
    _write(tmp_path, "catalog/src/main/resources/application.properties",
           "spring.application.name=catalog-service\nspring.webflux.base-path=/${spring.application.name}\n")
    assert declared_routes(tmp_path) == ["/catalog-service/actuator/health"]


def test_no_actuator_dependency_no_actuator_route(tmp_path):
    _write(tmp_path, "pom.xml", "<artifactId>spring-boot-starter-web</artifactId>")
    assert declared_routes(tmp_path) == []


def test_nest_controller_and_express_inline_and_gin_groups_skipped(tmp_path):
    _write(tmp_path, "api/health.controller.ts", "@Controller('health')\nexport class H {}")
    _write(tmp_path, "src/worker.ts", "app.use('/api/status', (req, res) => { res.json({}) });")
    _write(tmp_path, "pg/main.go", 'g.GET("/system", h)')
    routes = declared_routes(tmp_path)
    assert routes[0] == "/health" and len(routes) == 2  # saglik ucu + ilk statik GET


def test_node_modules_and_tests_are_not_scanned(tmp_path):
    _write(tmp_path, "node_modules/x/index.js", "app.get('/healthz', h)")
    _write(tmp_path, "tests/a.rs", 'x.route("/healthz", get(h))')
    assert declared_routes(tmp_path) == []
