"""Connect Phone: a second, on-demand listener for a phone on the same Wi-Fi or hotspot.

The main server stays on 127.0.0.1:8765, local only. Connect starts this one on 0.0.0.0:8766 with a new
random token; the QR code holds http://<lan-ip>:8766/?t=<token>. The first visit trades the token for an
HttpOnly, SameSite=Strict session cookie. Disconnect (or a new Connect, or 30 minutes without a request,
or the app stopping) ends it, and every session with it.

What a phone may do is an allowlist per role (server.PhoneHandler): a Guest browses, rates, rotates,
keeps albums and uploads into Inbox/; an Admin also moves, trashes, restores and reviews. Some things stay on the
Mac for everyone (shutdown, rescan, Finder, export, Connect). Anything not listed gets a 403, even with a session.
"""
import ipaddress
import os
import secrets
import socket
import subprocess
import sys
import threading
import time

from .listen import ExclusiveHTTPServer

PORT = int(os.environ.get("PHOTOLIB_PHONE_PORT", "8766"))
BIND = os.environ.get("PHOTOLIB_PHONE_BIND", "0.0.0.0")     # tests: 127.0.0.1, with PHOTOLIB_PHONE_IP=127.0.0.1
FIXED_IP = os.environ.get("PHOTOLIB_PHONE_IP") or None
IDLE_S = 30 * 60
COOKIE = "photolib_phone"
PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


GUEST, ADMIN = "guest", "admin"
ROLES = (GUEST, ADMIN)
ADMIN_CODE_S = 5 * 60                                   # an unscanned Admin code lapses after this


class PortBusy(Exception):
    pass


class NotOn(Exception):
    pass


class NotPrivate(Exception):
    pass


class _Listener(ExclusiveHTTPServer):
    """The phone listener. It remembers its open connections so a Disconnect can close them too: a phone's
    keep-alive socket or a video still streaming would otherwise keep its thread (and the connection) around.
    Connections idle for CONN_TIMEOUT_S are dropped by themselves."""
    daemon_threads = True
    block_on_close = False

    def __init__(self, addr, handler, conn_timeout):
        self.conn_timeout = conn_timeout
        self._conns, self._conns_lock = set(), threading.Lock()
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(self.conn_timeout)          # a silent phone can't hold a thread forever
        return sock, addr

    def process_request_thread(self, request, client_address):
        with self._conns_lock:
            self._conns.add(request)
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._conns_lock:
                self._conns.discard(request)

    def close_connections(self):
        with self._conns_lock:
            conns = list(self._conns)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)            # its handler thread sees EOF / a broken pipe and ends
            except OSError:
                pass
        return len(conns)


CONN_TIMEOUT_S = 60
STREAM_TIMEOUT_S = 30 * 60                              # a paused video stops reading: that is not a silent phone
STOP_TIMEOUT_S = 3.0


def lan_ip():
    """This Mac's address on the current network (it changes between home Wi-Fi and a hotspot)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))                 # no packet is sent: this only picks the outgoing interface
            ip = s.getsockname()[0]
        if not ip.startswith(("127.", "0.")):
            return ip
    except OSError:
        pass
    for dev in (("en0", "en1") if sys.platform == "darwin" else ()):   # macOS's ipconfig; Windows' is different
        try:
            ip = subprocess.run(["ipconfig", "getifaddr", dev], capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            ip = ""
        if ip:
            return ip
    return None


def is_private(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(a in n for n in PRIVATE)


class Phone:
    """The listener, its QR codes and its sessions. One per server process (server.PHONE).

    Two roles. A Guest code works for any number of phones until Disconnect or a new Connect.
    An Admin code works once: the first phone to use it gets the session and the code is spent. It is only made
    when this Mac is on a private network, only accepted from a private address, and lapses after ADMIN_CODE_S
    if nobody scans it. The role belongs to the session on the server; the page is only told it, for display."""

    def __init__(self, handler, bind=BIND, port=PORT, ip=FIXED_IP, idle_s=IDLE_S):
        self.handler, self.bind, self.port, self._ip, self.idle_s = handler, bind, port, ip, idle_s
        self.lock = threading.Lock()
        self._stopping = threading.Lock()              # a Connect waits until a stop has freed the port
        self.server = self.token = self.ip = None      # token: the Guest code
        self.admin = None                              # (token, expires) of the unscanned Admin code
        self.sessions = {}                              # session id -> {"role": "guest"|"admin", "seen": time}
        self.last = 0.0

    @property
    def on(self):
        return self.server is not None

    def connect(self, role=GUEST):
        """(Re)start with fresh codes: earlier QR codes and sessions stop working. role=ADMIN also makes an Admin code."""
        self.disconnect()
        ip = self._ip or lan_ip()
        if not ip:
            raise PortBusy("This Mac isn't on a network. Join the home Wi-Fi or the phone's hotspot, then try again.")
        try:
            srv = _Listener((self.bind, self.port), self.handler, CONN_TIMEOUT_S)
        except OSError as e:
            raise PortBusy(f"Port {self.port} is in use by another program ({e.strerror}). "
                           "Close the other program (or another copy of Photos) and try again.")
        with self.lock:
            self.server, self.ip, self.token, self.admin = srv, ip, secrets.token_urlsafe(32), None
            self.sessions.clear()
            self.last = time.time()
        threading.Thread(target=srv.serve_forever, daemon=True, name="photolib-phone").start()
        threading.Thread(target=self._idle, args=(srv,), daemon=True, name="photolib-phone-idle").start()
        return self.code(role) if role == ADMIN else self.status()

    def code(self, role):
        """A code for `role` on the running listener, without ending anyone's session. Guest: the current code.
        Admin: a new single-use code (an older unscanned one stops working)."""
        if role not in ROLES:
            raise ValueError("role must be guest or admin")
        with self.lock:
            if not self.server:
                raise NotOn("Phone connection is off. Press Connect first.")
            if role == ADMIN:
                if not is_private(self.ip):
                    raise NotPrivate(f"{self.ip} is not a home-network address. Admin works only on your own Wi-Fi "
                                     "or your own hotspot; use Guest here.")
                self.admin = (secrets.token_urlsafe(32), time.time() + ADMIN_CODE_S)
        return self.status()

    def disconnect(self, timeout=STOP_TIMEOUT_S):
        """End the listener and every session. Never hangs: the accept loop gets `timeout` seconds to stop, open
        phone connections (keep-alive, a video streaming) are shut, and the port is freed either way.
        True if everything stopped in time."""
        if not self._stopping.acquire(timeout=timeout):   # another disconnect is stuck: don't queue behind it
            return False
        try:
            with self.lock:
                srv, self.server, self.token, self.admin = self.server, None, None, None
                self.sessions.clear()
            if not srv:
                return True
            t = threading.Thread(target=srv.shutdown, daemon=True, name="photolib-phone-stop")
            t.start()
            t.join(timeout)
            if hasattr(srv, "close_connections"):
                srv.close_connections()
            srv.server_close()                          # frees the port for the next Connect
            return not t.is_alive()
        finally:
            self._stopping.release()

    def _idle(self, srv):
        while self.server is srv:
            time.sleep(min(30, self.idle_s / 4))
            if self.server is srv and time.time() - self.last > self.idle_s:
                self.disconnect()

    def touch(self):
        self.last = time.time()

    def _admin_token(self):
        if self.admin and time.time() > self.admin[1]:
            self.admin = None
        return self.admin[0] if self.admin else None

    def trade(self, token, client_ip=None):
        """A valid code from a QR code -> a new session id, else None. An Admin code is spent by its first use,
        and is refused (and stays unspent) from an address that isn't private."""
        if not isinstance(token, str):
            return None
        with self.lock:
            role = None
            if self.token and secrets.compare_digest(token, self.token):
                role = GUEST
            else:
                adm = self._admin_token()
                if adm and secrets.compare_digest(token, adm) and is_private(client_ip):
                    role, self.admin = ADMIN, None
            if not role:
                return None
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = {"role": role, "seen": time.time()}
            return sid

    def role(self, sid):
        """The session's role ("guest" / "admin"), or None for no session."""
        with self.lock:
            s = self.sessions.get(sid) if self.server and sid else None
            if not s:
                return None
            s["seen"] = time.time()
            return s["role"]

    def valid(self, sid):
        return self.role(sid) is not None

    def host(self):
        return f"{self.ip}:{self.port}" if self.ip else None

    def status(self):
        with self.lock:
            adm = self._admin_token() if self.server else None
            roles = [s["role"] for s in self.sessions.values()]
            return {"on": self.on, "ip": self.ip, "port": self.port,
                    "url": f"http://{self.host()}/?t={self.token}" if self.on else None,
                    "admin_url": f"http://{self.host()}/?t={adm}" if adm else None,
                    "admin_expires_in": max(0, int(self.admin[1] - time.time())) if adm else None,
                    "private": is_private(self.ip) if self.ip else None,
                    "phones": len(roles), "guests": roles.count(GUEST), "admins": roles.count(ADMIN),
                    "idle_minutes": self.idle_s // 60}
