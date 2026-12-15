"""How the installer talks: in a console (one style for macOS and Windows), or as events for the setup windows.

Console: plain text when the output is not a terminal (a script, a test, a log) or NO_COLOR is set; colours
otherwise. Only ASCII and the Latin-1 range are drawn, so the old Windows console fonts show everything.

Events: with use_events() every call below becomes a small dict (title, section, line, info, step, done, numbered,
error, result), handed to a sink. The macOS setup app reads them as JSON lines from `install.py <command> --json`;
the Windows setup window installs its own sink and runs the same code in a thread. Nothing is ever asked in
events mode: the window owns every question and the installer only reports.
"""
import json
import locale
import os
import sys
import unicodedata

KO = (os.environ.get("LC_ALL") or os.environ.get("LANG") or (locale.getlocale()[0] or "")).lower().startswith("ko")
RULE = "-" * 54
_color = False
_open = False                                       # a step line is waiting for its result
_sink = None                                        # events mode: a function that takes one dict


def use_events(sink=None):
    """Report as events. Without a sink they are printed as JSON lines (one per line, flushed)."""
    global _sink
    if sink is None:
        def sink(event):
            sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    _sink = sink


def events():
    return _sink is not None


def emit(kind, **fields):
    if _sink is not None:
        fields["t"] = kind
        _sink(fields)


def t(ko, en):
    return ko if KO else en


def init():
    """Call once at start: UTF-8 output on any Windows code page, colours where the console understands them."""
    global _color
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                           # no console (a windowed exe), or an old Python
            pass
    _color = bool(sys.stdout and sys.stdout.isatty()) and "NO_COLOR" not in os.environ \
        and os.environ.get("TERM") != "dumb" and (sys.platform != "win32" or _enable_vt())


def _enable_vt():
    try:
        import ctypes
        k = ctypes.windll.kernel32
        handle = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(handle, mode.value | 0x0004))      # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


def interactive():
    """A person is at the keyboard (and SOY_NONINTERACTIVE is not set, as the tests do). Never in events mode."""
    return (_sink is None and os.environ.get("SOY_NONINTERACTIVE") != "1" and bool(sys.stdin) and sys.stdin.isatty()
            and bool(sys.stdout) and sys.stdout.isatty())


def paint(text, code):
    return "\033[%sm%s\033[0m" % (code, text) if _color else text


def bold(s):
    return paint(s, "1")


def gray(s):
    return paint(s, "90")


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s, n):
    return s + " " * max(0, n - width(s))


def _write(text="", end="\n"):
    if sys.stdout is not None:                      # a windowed exe has no console
        sys.stdout.write(text + end)
        sys.stdout.flush()


def close():
    """End a step line that has no result yet."""
    global _open
    if _open:
        if _sink is None:
            _write()
        _open = False


def blank():
    if _sink is None:
        close()
        _write()


def clear():
    if _color and _sink is None:
        sys.stdout.write("\033[2J\033[H")
        sys.stdout.flush()


def title(subtitle):
    close()
    if _sink is not None:
        return emit("title", text=subtitle)
    _write()
    _write("  " + bold("SoySauce Link"))
    _write("  " + gray(subtitle))
    _write("  " + gray(RULE))


def section(text):
    close()
    if _sink is not None:
        return emit("section", text=text)
    _write()
    _write("  " + bold(text))


STATES = {"ok": ("ok", "32"), "warn": ("!!", "33"), "bad": ("XX", "31"), "skip": ("--", "90")}


def line(state, text, id=None):
    """A checklist line: ok / warn / bad / skip, then the text. id names the check for the setup window."""
    close()
    if _sink is not None:
        return emit("line", state=state, text=text, id=id)
    tag, code = STATES[state]
    _write("    %s  %s" % (paint(tag, code), text))


def info(text):
    """A quiet detail line under a step or a check."""
    close()
    if _sink is not None:
        return emit("info", text=text)
    _write("        " + gray(text))


def step(i, n, label):
    """Start a step line; done() ends it with the result."""
    global _open
    close()
    if _sink is not None:
        return emit("step", i=i, n=n, label=label)
    _write("    %s  %s" % (gray("%d/%d" % (i, n)), pad(label, 24)), end="")
    _open = True


def done(text="", state="ok"):
    global _open
    if _sink is not None:
        return emit("done", text=text, state=state)
    code = {"ok": None, "warn": "33", "skip": "90", "bad": "31"}[state]
    _write(paint(text, code) if code else text)
    _open = False


def numbered(items):
    close()
    if _sink is not None:
        return emit("numbered", items=list(items))
    for i, item in enumerate(items, 1):
        head, *rest = item.split("\n")
        _write("    %s  %s" % (bold(str(i)), head))
        for r in rest:
            _write("       " + gray(r))


def ask(prompt):
    close()
    if _sink is not None:                           # the window asks, never the installer
        return ""
    try:
        return input("  " + prompt).strip()
    except EOFError:
        return "q"


def error(message):
    close()
    if _sink is not None:
        return emit("error", text=message)
    _write()
    _write("  %s  %s" % (paint(t("오류", "Error"), "31;1"), message))


def guarded(fn, *args):
    """Run fn; a SystemExit with a message is shown as an error line. Returns the exit code."""
    code = _guarded(fn, *args)
    emit("result", code=code)
    return code


def _guarded(fn, *args):
    try:
        code = fn(*args)
        return code or 0
    except SystemExit as e:
        if isinstance(e.code, str):
            error(e.code)
            return 1
        return e.code or 0
    except KeyboardInterrupt:
        close()
        _write()
        return 130
    except Exception as e:                          # the window must hear about it, not die silently
        if _sink is None:
            raise
        error("%s: %s" % (type(e).__name__, e))
        return 1
