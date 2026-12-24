"""`n <surum>` Node'u curl/wget ile indirir; eclipse-temurin gibi imajlarda ikisi de yok (cezarykluczynski/stapi:
"curl or wget command required" -> apt'nin eski Node'u ile on yuz derlemesi dustu)."""
import pytest

from backend.services import go_embed, polyglot, rust_embed


@pytest.mark.parametrize("prelude", [go_embed._APT_NODE, polyglot.JAVA_NODE_PRELUDE, rust_embed._NODE_APT])
def test_node_prelude_installs_curl_before_npm(prelude):
    packages = prelude.split("--no-install-recommends ")[1].split("||")[0].strip(" )").split()
    assert {"curl", "ca-certificates", "nodejs", "npm"} <= set(packages)
