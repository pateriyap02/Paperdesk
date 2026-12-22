"""Account connection lifecycle. Only non-sensitive status is returned to the view."""

from brokers import FIELDS, authenticate
from credential_file import version, write_credentials
import time
from threading import Lock
from markets import (
    Angel,
    CredentialsRejected,
    Problem,
    angel_seed,
    datekey,
    read_fields,
)

ANGEL_NAME = "Angel One"


class Connections:
    def __init__(self, w):
        self.w = w
        self.path = w.home / "credentials.rtf"
        self.stamp = None
        self.mutex = {name: Lock() for name in (ANGEL_NAME, *FIELDS)}
        self.enabled = {name: False for name in self.mutex}
        self.paused = set()
        self.blocked = set()
        self.retry = {name: 0 for name in self.mutex}
        self.wait = {name: 5 for name in self.mutex}
        self.status = {name: "Checking file" for name in self.mutex}
        self.login_day = None
        self.last_login = 0
        self.generation = {name: 0 for name in self.mutex}
        self.manual = {}
        self.sessions = {}

    def clear(self, name):
        self.sessions.pop(name, None)
        self.w.book.connected.discard(name)
        if name in FIELDS:
            for q in self.w.book.prices.values():
                if q.get("source") == name:
                    q["seen"] = 0

    def scan(self):
        try:
            info = self.path.stat()
            stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = ()
        if stamp == self.stamp:
            return
        fields = read_fields(self.path) if stamp else {}
        auto = {name: all(fields.get(k) for k in labels) for name, labels in FIELDS.items()}
        auto[ANGEL_NAME] = bool(angel_seed(fields))
        with self.w.lock:
            self.stamp = stamp
            self.w.hasCredentials = bool(stamp)
            for name in self.mutex:
                self.enabled[name] = auto[name]
                if name in self.paused:
                    continue
                if name in self.manual:
                    continue
                session = self.sessions.get(name)
                if session and (session.identity, session.secret) != tuple(
                    fields.get(k) for k in FIELDS[name]
                ):
                    self.clear(name)
                if name in self.w.book.connected:
                    continue
                self.generation[name] += 1
                self.blocked.discard(name)
                self.retry[name] = 0
                self.status[name] = (
                    "Connecting"
                    if auto[name]
                    else ("Code needed" if name == ANGEL_NAME else "Key needed")
                )
                self.w.error(name)

    def watch(self):
        while True:
            try:
                self.scan()
                self.w.error("Credentials")
            except Exception as exc:
                self.w.error("Credentials", exc)
            time.sleep(3)

    def pause(self, name):
        with self.w.lock:
            self.generation[name] += 1
            self.paused.add(name)
            self.w.book.connected.discard(name)
            self.status[name] = "Paused until restart"
            self.w.error(name)
            if name == ANGEL_NAME:
                self.w.angel.headers = None
                self.w.angel.stream_headers = None
            else:
                self.manual.pop(name, None)
                self.clear(name)

    def failed(self, name, e):
        with self.w.lock:
            self.clear(name)
            if isinstance(e, CredentialsRejected):
                self.blocked.add(name)
                self.status[name] = "Check credentials"
            else:
                self.retry[name] = time.time() + self.wait[name]
                self.wait[name] = min(self.wait[name] * 2, 300)
                self.status[name] = "Retrying"
            self.w.error(name, e)

    def ensure(self, name, manual=False, value=None, persist=False):
        w = self.w
        if persist and (name not in FIELDS or not manual or value is None):
            raise Problem("Only reusable broker credentials can be saved.")
        if not self.mutex[name].acquire(False):
            if manual:
                raise Problem("Already connecting. Wait a moment.")
            return False
        try:
            with w.lock:
                if manual:
                    self.paused.discard(name)
                    self.blocked.discard(name)
                    self.retry[name] = 0
                    if name in FIELDS:
                        self.manual.pop(name, None)
                        if value is not None:
                            self.manual[name] = value
                        self.clear(name)
                if name in self.paused or name in self.blocked:
                    return False
                if name == ANGEL_NAME:
                    if self.login_day and datekey() != self.login_day:
                        w.angel.headers = None
                    active = bool(w.angel.headers)
                else:
                    active = name in self.sessions
                if active and not manual:
                    return True
                w.book.connected.discard(name)
                if not manual:
                    if not self.enabled[name] and name not in self.manual:
                        self.status[name] = "Code needed" if name == ANGEL_NAME else "Key needed"
                        return False
                    if time.time() < self.retry[name]:
                        return False
                    if name == ANGEL_NAME and self.last_login and time.time() - self.last_login < 32:
                        self.status[name] = "Retrying"
                        return False
                self.status[name] = "Connecting"
                gen = self.generation[name]
            try:
                if name == ANGEL_NAME:
                    candidate = Angel()
                    candidate.connect(self.path, value)
                else:
                    values = self.manual.get(name)
                    if not values:
                        fields = read_fields(self.path)
                        values = tuple(fields.get(k, "") for k in FIELDS[name])
                    if persist:
                        expected = version(self.path)
                    candidate = authenticate(name, values)
                with w.lock:
                    if gen != self.generation[name]:
                        return False
                    if name == ANGEL_NAME:
                        w.angel.stream_headers = candidate.stream_headers
                        w.angel.headers = candidate.headers
                        self.login_day = datekey()
                        self.last_login = time.time()
                    else:
                        if persist:
                            write_credentials(self.path, expected, name, values)
                            self.manual.pop(name, None)
                            self.enabled[name] = True
                            w.hasCredentials = True
                        self.sessions[name] = candidate
                    self.status[name] = "Connected"
                    self.wait[name] = 5
                    self.retry[name] = 0
                    w.book.connected.add(name)
                    w.error(name)
                    return True
            except Exception as e:
                with w.lock:
                    if gen != self.generation[name]:
                        return False
                    if persist or isinstance(e, CredentialsRejected):
                        self.manual.pop(name, None)
                    self.failed(name, e)
                if manual:
                    raise
                return False
        finally:
            self.mutex[name].release()
