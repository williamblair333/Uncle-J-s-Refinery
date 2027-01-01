"""Private Telegram replies for pending QF decisions."""
import json
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

CODE = r"[0-9a-f]{12}-[0-9a-f]{6}"


class Channel:
    def __init__(self, token, chat_id, api_base="https://api.telegram.org",
                 wait_seconds=900, clock=time.time):
        self._url = f"{api_base}/bot{token}/"
        self.chat_id = int(chat_id)
        self.wait_seconds = wait_seconds
        self.clock = clock
        self.pending = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.offset = 0
        self.ready = threading.Event()

    @classmethod
    def from_dir(cls, path):
        try:
            token = (Path(path) / "bot-token").read_text().strip()
            chat = (Path(path) / "chat-id").read_text().strip()
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError):
            # A bad file must not stop the service (it would restart-loop with the socket gone): no channel,
            # so send and spend are denied, and the reason goes to the journal. Never print the token.
            print("approval channel files unreadable; running with no approval channel", file=sys.stderr)
            return None
        try:
            return cls(token, chat) if token and chat else None
        except ValueError:
            print("chat-id is not a number; running with no approval channel", file=sys.stderr)
            return None

    def _post(self, method, **body):
        try:
            req = Request(self._url + method, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=body.get("timeout", 0) + 10) as response:
                data = json.load(response)
            if data["ok"] is True:
                return data["result"]
        except Exception:
            # Both the URL and the remote error body can contain the token.
            pass
        raise OSError("Telegram API request failed")

    def start(self):
        # Never raises: Telegram may be unreachable at boot. The poller skips the backlog once it gets through;
        # until then ask() refuses, so requests are denied rather than the service failing.
        self._thread = threading.Thread(target=self._poll, daemon=True)
        self._thread.start()

    def close(self):
        # Wake every waiting request: it is denied and logged now. Without this a stop hung until systemd
        # killed the service (90 s), and the request left no line in the log.
        with self._lock:
            self._stop.set()
            for entry in self.pending.values():
                if entry["result"] is None:
                    entry["result"] = "stopped"
                    entry["event"].set()

    def _skip_backlog(self):
        backlog = self._post("getUpdates", offset=-1, timeout=0)
        if backlog:
            self.offset = backlog[-1]["update_id"] + 1
        self.ready.set()

    def _poll(self):
        while not self._stop.is_set():
            try:
                if not self.ready.is_set():
                    self._skip_backlog()
                    continue
                for update in self._post("getUpdates", offset=self.offset, timeout=25):
                    self.offset = update["update_id"] + 1
                    self.handle(update)
            except Exception:
                self._stop.wait(1)

    def ask(self, request, seq=0, head12="000000000000"):
        if not self.ready.is_set():
            raise OSError("approval channel not ready")
        code = request["item_sha256"][:12] + "-" + secrets.token_hex(3)
        text = (f'{request["action"]} {code} -> {request["dest"]}, '
                f'${request["cost_usd"]:.2f}. /approve {code} or /deny {code}\n'
                f'log seq {seq} head {head12}')
        if request["figure"] in text:
            raise ValueError("figure in approval message")
        event = threading.Event()
        with self._lock:
            if self._stop.is_set():
                raise OSError("approval channel closed")
            if code in self.pending:
                raise ValueError("duplicate approval code")
            entry = dict(event=event, result=None, created=self.clock(), request=request.copy())
            self.pending[code] = entry
        try:
            self._post("sendMessage", chat_id=self.chat_id, text=text)
            if event.wait(self.wait_seconds) and entry["result"] == "approve":
                return "approved"
            return "denied"
        finally:
            with self._lock:
                del self.pending[code]

    def handle(self, update):
        try:
            message = update["message"]
            chat, sender = message["chat"], message["from"]["id"]
            date = message["date"]
            if (chat["type"] != "private" or type(chat["id"]) is not int
                    or type(sender) is not int or chat["id"] != self.chat_id
                    or sender != self.chat_id or type(date) not in (int, float)):
                return
            match = re.fullmatch(rf"/(approve|deny) ({CODE})", message["text"])
        except (KeyError, TypeError):
            return
        if not match:
            return
        with self._lock:
            entry = self.pending.get(match[2])
            if entry is None or entry["result"] is not None:
                return
            created = entry["created"]
            if created - 5 <= date <= created + self.wait_seconds:
                entry["result"] = match[1]
                entry["event"].set()

    def show(self, code):
        with self._lock:
            entry = self.pending.get(code)
            return entry["request"].copy() if entry else None
