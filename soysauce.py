#!/usr/bin/env python3
"""The one entry point of the Windows programs (and handy for trying them with Python).

    SoySauceLink.exe        the bridge, no window (what starts at login)
    SoySauceLink-Setup.exe  the installer: a menu when opened by double-click, or
                            SoySauceLink-Setup.exe install | uninstall | status | selftest
    SoySauceLink-Setup.exe --about   the information window of the tray icon
    SoySauceLink-Setup.exe --cli   the same as a menu in a console; --snapshot DIR draws the window's screens
    python3 soysauce.py menu  the same menu on macOS (Setup.command in the disk image opens it)

tools/build_windows.py makes both with PyInstaller. With Python: python soysauce.py install, and so on.
"""
import os
import sys

FROZEN = getattr(sys, "frozen", False)
if not FROZEN:
    here = os.path.dirname(os.path.abspath(__file__))
    for sub in ("tools", "fakedaw", os.path.join("mcu", "studiopro-device"), "mcu"):
        sys.path.insert(0, os.path.join(here, sub))
    sys.path.insert(0, here)

COMMANDS = ("install", "uninstall", "status")


def is_setup():
    return FROZEN and "setup" in os.path.basename(sys.executable).lower()


def run_command(args):
    if args[0] == "selftest":
        import win_selftest
        return win_selftest.main()
    import install
    install.main(list(args))
    return 0


def menu():
    import install
    import ui
    t = ui.t
    items = [("1", t("설치", "Install"), ["install"]),
             ("2", t("제거", "Uninstall"), ["uninstall"]),
             ("3", t("상태 보기", "Show status"), ["status"])]
    if sys.platform == "win32":
        items.append(("4", t("점검 (자체 시험)", "Self-test"), ["selftest"]))
    while True:
        ui.clear()
        ui.title(t("StudioLive CS18AI와 Studio Pro 8을 연결합니다", "Connects the StudioLive CS18AI to Studio Pro 8"))
        state = install.installed()
        print()
        print("  %s  %s" % (ui.gray(ui.pad(t("상태", "State"), 6)),
                            t("설치됨", "Installed") if state else t("설치 안 됨", "Not installed")))
        print()
        for key, label, _ in items:
            print("  %s  %s" % (ui.bold(key), label))
        print("  %s  %s" % (ui.bold("0"), t("종료", "Quit")))
        print()
        choice = ui.ask(t("번호를 고르세요: ", "Choose a number: "))
        if choice in ("0", "q", ""):
            return 0
        for key, label, args in items:
            if choice == key:
                ui.guarded(run_command, args)
                print()
                ui.ask(t("Enter를 누르면 메뉴로 돌아갑니다. ", "Press Enter to go back to the menu. "))


def attach_console():
    """The windowed setup .exe has no console. Started from one with arguments (install, status, --cli), it borrows
    the console of the program that started it so the text appears there."""
    if sys.platform != "win32" or not FROZEN:
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8")
            sys.stderr = sys.stdout
            sys.stdin = open("CONIN$", "r", encoding="utf-8")
    except Exception:
        pass


def start_tray():
    """The icon in the notification area; the bridge runs the same without it."""
    try:
        import _thread
        import winservice
        import wintray
        wintray.start(winservice.log_file(), winservice.status_file(), _thread.interrupt_main)
    except Exception as e:
        print("tray icon unavailable: %r" % e, flush=True)


def main():
    args = sys.argv[1:]
    cli = bool(args) and (args[0] in COMMANDS or args[0] in ("selftest", "--cli"))
    if is_setup() and cli:
        attach_console()
    import ui
    ui.init()
    if args and (args[0] in COMMANDS or args[0] == "selftest"):
        code = ui.guarded(run_command, args)
        return code
    if args[:1] == ["--about"]:                     # the information window (the tray menu opens it)
        import winabout
        return winabout.main(args[1:])
    if args == ["menu"] or args == ["--cli"]:       # "menu": what the macOS Setup.command opens in Terminal
        return menu()
    if is_setup() or args[:1] == ["setup"]:         # the setup window
        import winsetup
        return winsetup.main(args[1:] if args[:1] == ["setup"] else args)
    if sys.platform == "win32":
        start_tray()
    import cs18bridge
    cs18bridge.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
