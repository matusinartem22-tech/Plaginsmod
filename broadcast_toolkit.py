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

_cu = None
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
__description__ = "Рассылка по выбранным чатам с нескольких аккаунтов сразу. Команды: .bc help"
__author__ = "you"
__version__ = "1.1.3"
__icon__ = "msg_send"
__sdk_version__ = ">=1.4.5.0"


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
            Text(text=".bc add  - добавить ТЕКУЩИЙ чат в список этого аккаунта"),
            Text(text=".bc add all  - добавить текущий чат в списки ВСЕХ аккаунтов"),
            Text(text=".bc add 1  или  .bc add 0,1  - добавить текущий чат в список указанных аккаунтов"),
            Text(text=".bc del  - убрать текущий чат из списка этого аккаунта"),
            Text(text=".bc list  - показать чаты этого аккаунта"),
            Text(text=".bc clear  - очистить список этого аккаунта"),
            Text(text=".bc accounts  - показать аккаунты и какие участвуют в рассылке"),
            Text(text=".bc acc all  или  .bc acc 1,2  - с каких аккаунтов слать (номера из .bc accounts)"),
            Text(text=".bc text <текст>  - задать текст рассылки"),
            Text(text=".bc start  - запустить рассылку"),
            Text(text=".bc stop  - остановить"),
            Text(text=".bc set count|delay|chatdelay|rounds <число>  - быстрые настройки"),
        ]

    # ---------- Хелперы ----------
    def _help_dialog(self, title, text):
        """Показать справку окном; если окно недоступно - уведомлением."""
        def do():
            try:
                from ui.alert import AlertDialogBuilder
                from client_utils import get_last_fragment
                fr = get_last_fragment()
                act = fr.getParentActivity() if fr else None
                if not act:
                    raise RuntimeError("no activity")
                b = AlertDialogBuilder(act)
                b.set_title(title)
                b.set_message(text)
                b.set_positive_button("OK", lambda bld, which: bld.dismiss())
                b.show()
            except Exception as e:
                try:
                    self.log("help dialog error: %s" % e)
                except Exception:
                    pass
                self._show(text.replace("\n", " | "))
        ui(do)
    def _show(self, msg):
        try:
            if BulletinHelper is not None:
                BulletinHelper.show_info(str(msg))
        except Exception as e:
            try:
                self.log("bulletin error: %s" % e)
            except Exception:
                pass

    def _send(self, account, peer, text):
        """Отправка от имени конкретного аккаунта; ошибки гасим, чтобы не падало приложение."""
        def do():
            try:
                sent = False
                if _cu is not None and hasattr(_cu, "send_text"):
                    try:
                        _cu.send_text(peer, text, account=account)
                        sent = True
                    except TypeError:
                        sent = False
                if not sent:
                    send_message({"peer": peer, "message": text})
            except Exception as e:
                try:
                    self.log("send error (acc %s): %s" % (account, e))
                except Exception:
                    pass
        ui(do)

    def _toast(self, msg: str):
        try:
            ui(lambda: self._show(msg))
        except Exception as e:
            self.log("toast error: %s" % e)

    def _accounts(self) -> List[int]:
        """Номера активированных (авторизованных) аккаунтов."""
        if jclass is not None:
            try:
                uc = jclass("org.telegram.messenger.UserConfig")
                out = []
                for i in range(int(uc.MAX_ACCOUNT_COUNT)):
                    if uc.getInstance(i).isClientActivated():
                        out.append(i)
                if out:
                    return out
            except Exception as e:
                self.log("accounts error: %s" % e)
        return [0]

    def _selected_accounts(self) -> List[int]:
        """Аккаунты, участвующие в рассылке (настройка 'accounts': all или 1,2)."""
        active = self._accounts()
        raw = str(self.get_setting("accounts", "all") or "all").strip().lower()
        if raw in ("", "all"):
            return active
        out = []
        for p in raw.split(","):
            v = _to_int(p, -1)
            if v >= 0 and v in active and v not in out:
                out.append(v)
        return out

    def _chats(self, account=0) -> List[int]:
        raw = self.get_setting("chats_%d" % account, None)
        if raw is None:
            raw = self.get_setting("chats", "") if account == 0 else ""  # старый общий список
        out = []
        for p in str(raw or "").split(","):
            v = _to_int(p, 0)
            if v and v not in out:
                out.append(v)
        return out

    def _save_chats(self, account, chats: List[int]):
        self.set_setting("chats_%d" % account, ",".join(str(c) for c in chats))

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
        text = str(self.get_setting("text", "") or "")
        accounts = [a for a in self._selected_accounts() if self._chats(a)]
        if not accounts:
            self._toast("Нет аккаунтов со списком чатов. В нужном чате: .bc add")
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
        sent = [0]
        alive = [len(accounts)]

        def run_account(acc):
            chats = self._chats(acc)

            def plan():
                r = 0
                while rounds == 0 or r < rounds:
                    for peer in chats:
                        for k in range(count):
                            yield peer, (chat_delay_ms if k == count - 1 else delay_ms)
                    r += 1

            it = plan()

            def step():
                if gen != self._gen:
                    return
                try:
                    peer, wait = next(it)
                except StopIteration:
                    alive[0] -= 1
                    if alive[0] <= 0:
                        self._running = False
                        self._toast("Рассылка завершена: отправлено %d" % sent[0])
                    return
                self._send(acc, peer, text)
                sent[0] += 1
                post(step, wait)

            post(step, 0)

        for acc in accounts:  # каждый аккаунт шлёт параллельно, со своими паузами
            run_account(acc)
        self._toast("Рассылка запущена: аккаунтов %d (.bc stop - остановить)" % len(accounts))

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
            arg = rest.strip().lower()
            if arg == "all":
                targets = self._accounts()
            elif arg:
                targets = [a for a in (_to_int(x, -1) for x in arg.replace(" ", "").split(","))
                           if a in self._accounts()]
                if not targets:
                    self._toast("Нет такого аккаунта. Номера: .bc accounts")
                    return cancel
            else:
                targets = [account]
            added = 0
            for acc in targets:
                chats = self._chats(acc)
                if peer not in chats:
                    chats.append(peer)
                    self._save_chats(acc, chats)
                    added += 1
            self._toast("Добавлен: %s (аккаунтов: %d, уже был в %d)" % (
                self._chat_name(account, peer), added, len(targets) - added))
        elif cmd == "del":
            chats = self._chats(account)
            if peer in chats:
                chats.remove(peer)
                self._save_chats(account, chats)
                self._toast("Убран. Осталось: %d" % len(chats))
            else:
                self._toast("Этого чата нет в списке")
        elif cmd == "list":
            chats = self._chats(account)
            if not chats:
                self._toast("Список аккаунта %d пуст" % account)
            else:
                names = [self._chat_name(account, c) for c in chats]
                self._toast("Аккаунт %d, чатов %d: %s" % (account, len(chats), ", ".join(names)))
        elif cmd == "clear":
            self._save_chats(account, [])
            self._toast("Список аккаунта %d очищен" % account)
        elif cmd in ("accounts", "acc"):
            if cmd == "acc" and rest.strip():
                val = rest.strip().lower()
                self.set_setting("accounts", "all" if val == "all" else val.replace(" ", ""))
            active = self._accounts()
            sel = self._selected_accounts()
            info = ["%d%s (чатов %d)" % (a, "*" if a in sel else "", len(self._chats(a))) for a in active]
            self._toast("Аккаунты (* участвуют): " + ", ".join(info) + ". Текущий: %d" % account)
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
        elif cmd == "help":
            self._help_dialog("Рассылка: команды", ('РАССЫЛКА (%sbc)\n\n%sbc add\nДобавляет текущий чат в список рассылки этого аккаунта. Писать в нужном чате.\n\n%sbc add all\nДобавляет текущий чат в списки ВСЕХ ваших аккаунтов. Так не нужно заходить в каждый аккаунт.\n\n%sbc add 0,1\nДобавляет текущий чат в списки только указанных аккаунтов (номера смотрите в %sbc accounts).\n\n%sbc del\nУбирает текущий чат из списка этого аккаунта.\n\n%sbc list\nПоказывает чаты в списке этого аккаунта.\n\n%sbc clear\nПолностью очищает список этого аккаунта.\n\n%sbc accounts\nПоказывает аккаунты с номерами, число чатов у каждого. Звёздочка - аккаунт участвует в рассылке.\n\n%sbc acc all\nРассылка идёт со всех аккаунтов. Или %sbc acc 0,1 - только с указанных.\n\n%sbc text текст\nЗадаёт текст, который будет рассылаться.\n\n%sbc set count|delay|chatdelay|rounds число\nБыстрые настройки: count - сообщений в чат за раунд, delay - пауза между сообщениями (сек), chatdelay - пауза между чатами (сек), rounds - сколько раундов (0 - пока не %sbc stop).\n\n%sbc start\nЗапускает рассылку: каждый выбранный аккаунт шлёт текст в свои чаты одновременно. Можно вводить с любого аккаунта.\n\n%sbc stop\nОстанавливает рассылку на всех аккаунтах.\n\n%sbc help\nЭто окно (только команды рассылки).') % ((prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,)))
        else:
            self._toast("add [all|номера], del, list, clear, accounts, acc, text, set, start, stop - подробности в настройках плагина")

        return cancel