from typing import Any, List

import threading

from base_plugin import BasePlugin, HookResult, HookStrategy
from ui.settings import Header, Switch, Input, Text, Divider

# --- совместимость с разными версиями SDK ---
try:
    from android_utils import run_on_ui_thread
except Exception:
    run_on_ui_thread = None

try:
    from ui.bulletin import BulletinHelper
except Exception:
    BulletinHelper = None

try:
    import client_utils as _cu
    send_message = _cu.send_message
    _run_on_queue = getattr(_cu, "run_on_queue", None)
    _QUEUE = getattr(_cu, "PLUGINS_QUEUE", "pluginsQueue")
except Exception:
    send_message = None
    _run_on_queue = None
    _QUEUE = "pluginsQueue"


def post(fn, delay_ms=0):
    """Выполнить fn через delay_ms мс, не блокируя UI, при любой версии SDK."""
    if _run_on_queue is not None:
        try:
            _run_on_queue(fn, _QUEUE, int(delay_ms))
            return
        except Exception:
            pass
    t = threading.Timer(max(delay_ms, 0) / 1000.0, fn)
    t.daemon = True
    t.start()


def ui(fn):
    if run_on_ui_thread is not None:
        try:
            run_on_ui_thread(fn)
            return
        except Exception:
            pass
    fn()

try:
    from java import jclass
except Exception:
    jclass = None

__id__ = "broadcast_toolkit"
__name__ = "Broadcast Toolkit"
__description__ = "Рассылка сообщения по заранее выбранным чатам. Команды: .bc help"
__author__ = "you"
__version__ = "1.0.0"
__icon__ = "msg_send"


def _to_int(value, default):
    try:
        return int(str(value).strip())
    except Exception:
        return default


def _to_float(value, default):
    try:
        return float(str(value).strip().replace(",", "."))
    except Exception:
        return default


class BroadcastToolkit(BasePlugin):
    def on_plugin_load(self):
        self._gen = 0
        self._running = False
        self.add_on_send_message_hook()
        self.log("Broadcast Toolkit loaded")

    def on_plugin_unload(self):
        self._gen = getattr(self, "_gen", 0) + 1

    # ---------- Настройки ----------
    def create_settings(self) -> List[Any]:
        return [
            Header(text="Основное"),
            Switch(key="enabled", text="Включить команды", default=True),
            Input(key="prefix", text="Префикс команд", default="."),
            Header(text="Рассылка"),
            Input(key="text", text="Текст рассылки", default="",
                  subtext="Можно задать и командой .bc text <текст> (для многострочного)"),
            Input(key="count", text="Сообщений в каждый чат за раунд", default="1"),
            Input(key="delay", text="Пауза между сообщениями, сек", default="1",
                  subtext="0 = без паузы"),
            Input(key="chat_delay", text="Пауза между чатами, сек", default="2",
                  subtext="0 = без паузы"),
            Input(key="rounds", text="Сколько раундов", default="1",
                  subtext="0 = бесконечно, пока не .bc stop"),
            Divider(text="Команды (вводить в чате)"),
            Text(text=".bc add  - добавить ТЕКУЩИЙ чат в список"),
            Text(text=".bc del  - убрать текущий чат из списка"),
            Text(text=".bc list  - показать выбранные чаты"),
            Text(text=".bc clear  - очистить список"),
            Text(text=".bc text <текст>  - задать текст рассылки"),
            Text(text=".bc start  - запустить рассылку"),
            Text(text=".bc stop  - остановить"),
            Text(text=".bc set count|delay|chatdelay|rounds <число>  - быстрые настройки"),
        ]

    # ---------- Хелперы ----------
    def _show(self, msg):
        try:
            if BulletinHelper is not None:
                BulletinHelper.show_info(str(msg))
        except Exception as e:
            try:
                self.log("bulletin error: %s" % e)
            except Exception:
                pass

    def _send(self, peer, text):
        """Отправка в UI-потоке, любые ошибки гасим, чтобы не падало приложение."""
        def do():
            try:
                send_message({"peer": peer, "message": text})
            except Exception as e:
                try:
                    self.log("send error: %s" % e)
                except Exception:
                    pass
        ui(do)

    def _toast(self, msg: str):
        try:
            ui(lambda: self._show(msg))
        except Exception as e:
            self.log("toast error: %s" % e)

    def _chats(self) -> List[int]:
        raw = str(self.get_setting("chats", "") or "")
        out = []
        for p in raw.split(","):
            v = _to_int(p, 0)
            if v and v not in out:
                out.append(v)
        return out

    def _save_chats(self, chats: List[int]):
        self.set_setting("chats", ",".join(str(c) for c in chats))

    def _chat_name(self, account, did):
        if jclass is not None:
            try:
                mc = jclass("org.telegram.messenger.MessagesController").getInstance(account)
                if did > 0:
                    u = mc.getUser(did)
                    if u is not None:
                        name = ("%s %s" % (u.first_name or "", u.last_name or "")).strip()
                        if name:
                            return name
                else:
                    c = mc.getChat(-did)
                    if c is not None and c.title:
                        return str(c.title)
            except Exception as e:
                self.log("name error: %s" % e)
        return str(did)

    # ---------- Рассылка ----------
    def _start(self):
        chats = self._chats()
        text = str(self.get_setting("text", "") or "")
        if not chats:
            self._toast("Список пуст. В нужном чате: .bc add")
            return
        if not text.strip():
            self._toast("Нет текста. Задайте: .bc text <текст>")
            return

        count = max(_to_int(self.get_setting("count", "1"), 1), 1)
        delay_ms = int(max(_to_float(self.get_setting("delay", "1"), 1.0), 0.0) * 1000)
        chat_delay_ms = int(max(_to_float(self.get_setting("chat_delay", "2"), 2.0), 0.0) * 1000)
        rounds = max(_to_int(self.get_setting("rounds", "1"), 1), 0)  # 0 = бесконечно

        self._gen += 1
        gen = self._gen
        self._running = True

        def plan():
            r = 0
            while rounds == 0 or r < rounds:
                for ci, peer in enumerate(chats):
                    for k in range(count):
                        last_in_chat = (k == count - 1)
                        yield peer, (chat_delay_ms if last_in_chat else delay_ms)
                r += 1

        it = plan()
        sent = [0]

        def step():
            if gen != self._gen:
                return
            try:
                peer, wait = next(it)
            except StopIteration:
                self._running = False
                self._toast("Рассылка завершена: отправлено %d" % sent[0])
                return
            self._send(peer, text)
            sent[0] += 1
            post(step, wait)

        post(step, 0)
        self._toast("Рассылка запущена: чатов %d (.bc stop - остановить)" % len(chats))

    def _stop(self):
        self._gen += 1
        self._running = False
        self._toast("Рассылка остановлена")

    # ---------- Хук ----------
    def on_send_message_hook(self, account: int, params: Any) -> HookResult:
        try:
            return self._handle(account, params)
        except Exception as e:
            try:
                self.log("hook error: %s" % e)
                self._toast("Ошибка плагина: %s" % e)
            except Exception:
                pass
            msg = getattr(params, "message", "")
            if isinstance(msg, str) and msg.startswith("."):
                return HookResult(strategy=HookStrategy.CANCEL)  # сбой в команде
            return HookResult()  # обычные сообщения не трогаем

    def _handle(self, account, params):
        text = getattr(params, "message", None)
        if not isinstance(text, str) or not self.get_setting("enabled", True):
            return HookResult()

        prefix = self.get_setting("prefix", ".") or "."
        if not text.startswith(prefix + "bc"):
            return HookResult()

        body = text[len(prefix) + 2:]
        if body and not body[0].isspace():
            return HookResult()  # например ".bcd" - не наша команда
        body = body.strip()

        cancel = HookResult(strategy=HookStrategy.CANCEL)
        parts = body.split(None, 1)
        cmd = parts[0].lower() if parts else "help"
        rest = parts[1] if len(parts) > 1 else ""
        peer = getattr(params, "peer", 0)

        if cmd == "add":
            chats = self._chats()
            if peer in chats:
                self._toast("Чат уже в списке")
            else:
                chats.append(peer)
                self._save_chats(chats)
                self._toast("Добавлен: %s (всего %d)" % (self._chat_name(account, peer), len(chats)))
        elif cmd == "del":
            chats = self._chats()
            if peer in chats:
                chats.remove(peer)
                self._save_chats(chats)
                self._toast("Убран. Осталось: %d" % len(chats))
            else:
                self._toast("Этого чата нет в списке")
        elif cmd == "list":
            chats = self._chats()
            if not chats:
                self._toast("Список пуст")
            else:
                names = [self._chat_name(account, c) for c in chats]
                self._toast("Чатов %d: %s" % (len(chats), ", ".join(names)))
        elif cmd == "clear":
            self._save_chats([])
            self._toast("Список очищен")
        elif cmd == "text":
            if rest:
                self.set_setting("text", rest)
                self._toast("Текст сохранён (%d симв.)" % len(rest))
            else:
                self._toast("Формат: %sbc text <текст>" % prefix)
        elif cmd == "set":
            p = rest.split()
            keys = {"count": "count", "delay": "delay", "chatdelay": "chat_delay", "rounds": "rounds"}
            if len(p) == 2 and p[0].lower() in keys:
                self.set_setting(keys[p[0].lower()], p[1])
                self._toast("%s = %s" % (p[0], p[1]))
            else:
                self._toast("Формат: %sbc set count|delay|chatdelay|rounds <число>" % prefix)
        elif cmd == "start":
            self._start()
        elif cmd == "stop":
            self._stop()
        else:
            self._toast("add, del, list, clear, text, set, start, stop - подробности в настройках плагина")

        return cancel