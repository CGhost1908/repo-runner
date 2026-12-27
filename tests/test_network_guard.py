import socket

import pytest


def test_external_connect_blocked():
    with socket.socket() as s, pytest.raises(RuntimeError, match="ag erisimi yasak"):
        s.connect(("140.82.112.3", 443))
