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
except Exception:  # на случай нестандартной сборки
    jclass = None

__id__ = "repeat_toolkit"
__name__ = "Repeat Toolkit"
__description__ = "Повтор сообщений, мут чата и мелкие команды. Команды вводятся прямо в чате (.help)"
__author__ = "you"
__version__ = "1.0.1"
__icon__ = "msg_info"

FOREVER = 2147483647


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


class RepeatToolkit(BasePlugin):
    def on_plugin_load(self):
        self._gen = 0  # «поколение» рассылки: увеличиваем, чтобы остановить задачи
        self.add_on_send_message_hook()
        self.log("Repeat Toolkit loaded")

    def on_plugin_unload(self):
        self._gen = getattr(self, "_gen", 0) + 1

    # ---------- Настройки ----------
    def create_settings(self) -> List[Any]:
        return [
            Header(text="Основное"),
            Switch(key="enabled", text="Включить команды", default=True),
            Input(key="prefix", text="Префикс команд", default=".",
                  subtext="Сообщение должно начинаться с него"),
            Header(text="Повтор сообщений"),
            Input(key="max_count", text="Максимум повторов за раз", default="0",
                  subtext="0 = без лимита"),
            Input(key="delay", text="Задержка между сообщениями, сек", default="0",
                  subtext="0 = без задержки (Telegram сам может притормозить отправку)"),
            Divider(text="Команды"),
            Text(text=".rep 10 привет  - отправить 10 раз"),
            Text(text=".repd 10 0.5 привет  - 10 раз с задержкой 0.5 с"),
            Text(text=".stop  - остановить повтор"),
            Text(text=".help  - показать все команды (повтор + рассылка)"),
            Text(text=".mute [минуты]  - заглушить чат (без числа - навсегда)"),
            Text(text=".unmute  - включить уведомления чата"),
            Text(text=".rev текст  - перевернуть текст"),
            Text(text=".mock текст  - пЕрЕмЕжАюЩиЙсЯ рЕгИсТр"),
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

    def _limits(self):
        max_count = max(_to_int(self.get_setting("max_count", "0"), 0), 0)  # 0 = без лимита
        delay = max(_to_float(self.get_setting("delay", "0"), 0.0), 0.0)
        return max_count, delay

    # ---------- Повтор ----------
    def _start_repeat(self, peer, text, count, delay):
        max_count, _ = self._limits()
        if max_count and count > max_count:
            count = max_count
            self._toast("Лимит повторов: %d" % max_count)
        delay_ms = int(max(delay, 0.0) * 1000)

        self._gen += 1
        gen = self._gen
        total = count

        def step(i):
            if gen != self._gen:  # остановили
                return
            self._send(peer, text)
            if i + 1 >= total:
                self._toast("Готово: отправлено %d" % total)
                return
            post(lambda: step(i + 1), delay_ms)

        post(lambda: step(0), 0)
        self._toast("Отправляю %d шт. (.stop - остановить)" % total)

    # ---------- Мут ----------
    def _mute(self, account, peer, minutes):
        if jclass is None:
            self._toast("Мут недоступен в этой сборке")
            return

        def do():
            try:
                NC = jclass("org.telegram.messenger.NotificationsController")
                CM = jclass("org.telegram.tgnet.ConnectionsManager")
                nc = NC.getInstance(account)
                if minutes <= 0:
                    until = FOREVER
                else:
                    until = int(CM.getInstance(account).getCurrentTime()) + minutes * 60
                try:
                    nc.muteUntil(peer, 0, until)
                except Exception:
                    nc.muteUntil(peer, until)  # старая сигнатура
                self._toast("Чат заглушён" + (" на %d мин" % minutes if minutes > 0 else " навсегда"))
            except Exception as e:
                self.log("mute error: %s" % e)
                self._toast("Не удалось заглушить: %s" % e)

        ui(do)

    def _unmute(self, account, peer):
        if jclass is None:
            self._toast("Мут недоступен в этой сборке")
            return

        def do():
            try:
                NC = jclass("org.telegram.messenger.NotificationsController")
                nc = NC.getInstance(account)
                try:
                    nc.setDialogNotificationsSettings(peer, 0, NC.SETTING_MUTE_UNMUTE)
                except Exception:
                    nc.muteUntil(peer, 0, 0)
                self._toast("Уведомления включены")
            except Exception as e:
                self.log("unmute error: %s" % e)
                self._toast("Не удалось включить уведомления: %s" % e)

        ui(do)

    # ---------- Хук исходящих ----------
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
        if not text.startswith(prefix):
            return HookResult()

        body = text[len(prefix):].strip()
        if not body:
            return HookResult()
        parts = body.split(None, 1)
        cmd = parts[0].lower()
        rest = parts[1] if len(parts) > 1 else ""
        peer = getattr(params, "peer", 0)
        cancel = HookResult(strategy=HookStrategy.CANCEL)

        if cmd == "rep":
            # .rep <N> <текст>
            p = rest.split(None, 1)
            if len(p) < 2 or _to_int(p[0], 0) < 1:
                self._toast("Формат: %srep 10 текст" % prefix)
                return cancel
            _, delay = self._limits()
            self._start_repeat(peer, p[1], _to_int(p[0], 1), delay)
            return cancel

        if cmd == "repd":
            # .repd <N> <задержка> <текст>
            p = rest.split(None, 2)
            if len(p) < 3 or _to_int(p[0], 0) < 1:
                self._toast("Формат: %srepd 10 0.5 текст" % prefix)
                return cancel
            self._start_repeat(peer, p[2], _to_int(p[0], 1), _to_float(p[1], 0.0))
            return cancel

        if cmd == "stop":
            self._gen += 1
            self._toast("Повтор остановлен")
            return cancel

        if cmd == "mute":
            self._mute(account, peer, _to_int(rest, 0) if rest else 0)
            return cancel

        if cmd == "unmute":
            self._unmute(account, peer)
            return cancel

        if cmd == "rev" and rest:
            params.message = rest[::-1]
            return HookResult(strategy=HookStrategy.MODIFY, params=params)

        if cmd == "mock" and rest:
            params.message = "".join(
                c.upper() if i % 2 else c.lower() for i, c in enumerate(rest)
            )
            return HookResult(strategy=HookStrategy.MODIFY, params=params)

        if cmd == "help":
            self._help_dialog("Все команды", ('Повтор и утилиты:\n%srep 10 текст - отправить 10 раз\n%srepd 10 0.5 текст - 10 раз с паузой 0.5 с\n%sstop - остановить повтор\n%smute [минуты] - заглушить чат (без числа - навсегда)\n%sunmute - включить уведомления\n%srev текст - перевернуть текст\n%smock текст - пЕрЕмЕжАюЩиЙсЯ рЕгИсТр\n%shelp - эта справка\n\nРассылка (.bc):\n%sbc add - добавить текущий чат в список этого аккаунта\n%sbc add all - добавить во все аккаунты\n%sbc add 0,1 - добавить в указанные аккаунты\n%sbc del - убрать текущий чат\n%sbc list - чаты этого аккаунта\n%sbc clear - очистить список\n%sbc accounts - аккаунты и их чаты\n%sbc acc all | 0,1 - с каких аккаунтов слать\n%sbc text <текст> - текст рассылки\n%sbc set count|delay|chatdelay|rounds <число>\n%sbc start - запустить рассылку\n%sbc stop - остановить') % ((prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,prefix,)))
            return cancel

        return HookResult()  # неизвестная команда - отправляем как обычный текст