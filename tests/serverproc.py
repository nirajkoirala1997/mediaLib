"""A real `python -m photolib.server` for tests, the same on macOS, Linux and Windows.

- Output is read by a thread as it comes, so a full pipe never stalls the server and a child process that keeps
  the pipe open (Windows) never blocks the test: `output()` waits at most `timeout`.
- `interrupt()` is Ctrl-C. Windows can't send SIGINT to another process, so the server is started in its own
  process group and gets Ctrl-Break (SIGBREAK, which the server handles like Ctrl-C).
"""
import signal
import subprocess
import sys
import threading

WINDOWS = sys.platform == "win32"


class Server:
    def __init__(self, args, env, cwd):
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
        self.p = subprocess.Popen([sys.executable, "-m", "photolib.server", *args], env=env, cwd=cwd,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags)
        self.pid = self.p.pid
        self._chunks = []
        self._eof = threading.Event()
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        try:
            for chunk in iter(lambda: self.p.stdout.read1(65536), b""):
                self._chunks.append(chunk)
        except (OSError, ValueError):
            pass
        finally:
            self._eof.set()

    def poll(self):
        return self.p.poll()

    def wait(self, timeout):
        return self.p.wait(timeout)

    @property
    def returncode(self):
        return self.p.returncode

    def interrupt(self):
        self.p.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)

    def output(self, timeout=5):
        """Everything printed so far; after exit, waits up to `timeout` for the pipe to close."""
        if self.p.poll() is not None:
            self._eof.wait(timeout)
        return b"".join(self._chunks).decode(errors="replace")

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
            try:
                self.p.wait(5)
            except subprocess.TimeoutExpired:
                pass
        self._eof.wait(2)
        try:
            self.p.stdout.close()
        except Exception:
            pass
