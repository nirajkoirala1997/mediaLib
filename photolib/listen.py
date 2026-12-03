"""An HTTP server that refuses a port another program already has, on every OS.

http.server sets SO_REUSEADDR. On macOS/Linux that only lets a restart bind past TIME_WAIT; on Windows it lets a
second program bind the same port and steal connections. So on Windows: no SO_REUSEADDR, and SO_EXCLUSIVEADDRUSE.
"""
import socket
import socketserver
import sys
from http.server import ThreadingHTTPServer

WINDOWS = sys.platform == "win32"


class ExclusiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = not WINDOWS

    def server_bind(self):
        """HTTPServer.server_bind also looks up the host's name (socket.getfqdn, reverse DNS), which can block for
        minutes (seen on macOS CI after a restart). The name is only used for SERVER_NAME, so skip the lookup."""
        if WINDOWS:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port
