"""Fix #907: Go Gin/Echo router group onekleri kok-404 rota kanitinda birlestirilir (yalniz kanit; olcut degismez).

Kanit (10di): uozi-tech/cosy sinifi, `g := r.Group("/api")` + `g.GET("/...")`. Ag yok: sahte `get`, tmp_path.
"""
import httpx

from tools.trials.alt_route import alt_route_evidence, declared_routes


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_group_prefixed_route(tmp_path):
    _write(tmp_path, "router/r.go", 'r := gin.Default()\ng := r.Group("/api")\ng.GET("/users", list)\n')
    assert declared_routes(tmp_path) == ["/api/users"]


def test_nested_group(tmp_path):
    _write(tmp_path, "router/r.go", 'r := gin.New()\napi := r.Group("/api")\nv1 := api.Group("/v1")\nv1.GET("/items", p)\n')
    assert declared_routes(tmp_path) == ["/api/v1/items"]


def test_nested_group_defined_before_parent_in_text(tmp_path):
    _write(tmp_path, "r.go", 'r := echo.New()\nv1 := api.Group("/v1")\napi := r.Group("/api")\nv1.GET("/items", p)\n')
    assert declared_routes(tmp_path) == ["/api/v1/items"]


def test_no_prefix_same_output(tmp_path):
    _write(tmp_path, "main.go", 'r := gin.Default()\nr.GET("/items", p)\n')
    assert declared_routes(tmp_path) == ["/items"]


def test_unresolvable_group_not_guessed(tmp_path):
    _write(tmp_path, "r.go", 'func reg(g *gin.RouterGroup) {\n g.GET("/x", h)\n}\nz := r.Group(prefix)\nz.GET("/y", h)\n')
    assert declared_routes(tmp_path) == []


def test_existing_894_routes_unchanged(tmp_path):
    _write(tmp_path, "src/a.ts", "app.get('/api/status', (req, res) => {})")
    assert declared_routes(tmp_path) == ["/api/status"]
    _write(tmp_path, "core/m.rs", 'Router::new().route("/healthz", get(h))')
    assert declared_routes(tmp_path)[0] == "/healthz"


def test_root_200_behavior_same_and_no_external_request(tmp_path):
    _write(tmp_path, "r.go", 'r := gin.Default()\ng := r.Group("/api")\ng.GET("/users", l)\n')
    asked = []

    def get(url, **kw):
        asked.append(url)
        return httpx.Response(200)

    assert alt_route_evidence(str(tmp_path), {"8301": 200}, {8301}, get) == ({}, [])
    assert asked == []
    roots = {"8301": 404}
    field, lines = alt_route_evidence(str(tmp_path), roots, {8301}, get)
    assert lines == ["[HEALTH] root 404 -> /api/users -> 200"]
    assert field == {"8301": {"route": "/api/users", "status": 200}}
    assert roots == {"8301": 404}
    assert asked and all(u.startswith(("http://127.0.0.1:8301/", "https://127.0.0.1:8301/")) for u in asked)
