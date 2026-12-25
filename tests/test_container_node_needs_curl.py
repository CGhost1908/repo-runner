"""`n <surum>` Node'u curl/wget ile indirir; eclipse-temurin gibi imajlarda ikisi de yok (cezarykluczynski/stapi:
"curl or wget command required" -> apt'nin eski Node'u ile on yuz derlemesi dustu)."""
from backend.services import container_node


def test_node_prelude_installs_curl_before_n():
    prelude = container_node.prelude()
    assert prelude.index("--no-install-recommends curl ca-certificates") < prelude.index("curl -fsSL") < prelude.index("&& n 24")
