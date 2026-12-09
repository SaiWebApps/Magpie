"""Block non-loopback network connections when MAGPIE_TEST_OFFLINE=1."""

import os
import socket

if os.environ.get("MAGPIE_TEST_OFFLINE") == "1":
    _orig_connect = socket.socket.connect
    _orig_connect_ex = socket.socket.connect_ex

    def _check(addr):
        if isinstance(addr, tuple) and addr:
            host = str(addr[0])
            if host not in ("127.0.0.1", "::1", "localhost", ""):
                raise OSError(f"External network blocked in offline test mode: {addr!r}")

    def _guarded_connect(self, addr):
        _check(addr)
        return _orig_connect(self, addr)

    def _guarded_connect_ex(self, addr):
        _check(addr)
        return _orig_connect_ex(self, addr)

    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
