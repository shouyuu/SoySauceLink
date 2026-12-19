#!/usr/bin/env python3
"""Install SoySauce Link on macOS: Studio Pro device, knob mapping, menu bar app and login item.

    python3 install.py install [--dry-run] [--no-service]
    python3 install.py uninstall [--yes] [--keep-logs]
    python3 install.py status

install does what mcu/README.md lists as steps 1-3 and the login item of the automatic start:
  1. generates the device files and copies them to Studio Pro's "User Devices" folder,
  2. writes the knob mapping ("PreSonus CS18AI.surfacedata") from the console's own knob layout,
  3. adds the external device "CS18AI" (ports "CS18AI") to Studio Pro's MusicDevices.settings, after a backup,
  4. builds and registers the menu bar app (mcu/autostart.py install).
Studio Pro must be closed while these files are written.
What is left to the user is printed at the end.

--devices-dir, --surface-data and --music-devices point the file steps somewhere else (for trying it out);
--no-device-entry leaves step 3 to the user.

uninstall removes everything install made, in one go: the external device entry, the device and mapping files, the
login item, the menu bar app, the program copy, the settings and the logs. Studio Pro must be closed. The backups
of Studio Pro's settings file stay. install leaves a double-click copy of the uninstaller in ~/Applications.
"""
import argparse
import filecmp
import locale
import os
import shutil
import re
import subprocess
import sys
import time
import uuid
import webbrowser
import xml.dom.minidom

FROZEN = getattr(sys, "frozen", False)             # the Windows .exe built by tools/build_windows.py
ROOT = sys._MEIPASS if FROZEN else os.path.dirname(os.path.abspath(__file__))     # where the shipped files are
MCU = os.path.join(ROOT, "mcu")
DEVICE_SRC = os.path.join(MCU, "studiopro-device")
SURFACE_SRC = os.path.join(DEVICE_SRC, "surface")
DEVICE_FILES = ("CS18AI.device", "CS18AI.surface.xml", "CS18AIComponent.js", "CS18AIDevice.js")
sys.path.insert(0, MCU)
sys.path.insert(0, DEVICE_SRC)
import consolename  # noqa: E402
import sysdirs  # noqa: E402
import ui  # noqa: E402

WINDOWS = sysdirs.is_windows()
DEVICES = sysdirs.user_devices_dir()
SURFACE_DATA = sysdirs.surface_data_dir()
MAPPING = "PreSonus CS18AI.surfacedata"
SUPPORT = sysdirs.support_dir()                     # the program copy, id, settings
LOGS = sysdirs.log_dir()
UNINSTALLER = os.path.expanduser("~/Applications/Uninstall SoySauce Link.command")      # macOS
MUSIC_DEVICES = sysdirs.music_devices_file()
PORT = "CS18AI"
KO = ui.KO
t = ui.t
LOOPMIDI_URL = "tobias-erichsen.de/software/loopmidi.html"
LOOPMIDI_ID = "TobiasErichsen.loopMIDI"             # its winget package
run_visible = subprocess.run                        # the three below are replaced by the tests
open_page = webbrowser.open
which = shutil.which


def fail(ko, en):
    """Stop with a message; the caller of main() (or ui.guarded) shows it."""
    sys.exit(ko if KO else en)


studio_pro_running = sysdirs.studio_pro_running


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def check_system(args):
    if sys.platform not in ("darwin", "win32"):
        fail("macOS와 Windows에서만 설치할 수 있습니다.", "this installer is for macOS and Windows only.")
    if sys.version_info < (3, 8):
        fail("Python 3.8 이상이 필요합니다.", "Python 3.8 or newer is required.")


def ports_missing():
    """Windows has no virtual MIDI ports of its own: the two loopMIDI ports have to exist."""
    import winmidi
    out_name, in_name = winmidi.port_names(PORT)
    outs, ins = winmidi.list_ports()
    return winmidi.find_device(outs, out_name) is None or winmidi.find_device(ins, in_name) is None


def loopmidi_exe():
    """The installed loopMIDI.exe, or None."""
    for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            path = os.path.join(base, "Tobias Erichsen", "loopMIDI", "loopMIDI.exe")
            if os.path.exists(path):
                return path
    return None


def offer_loopmidi():
    setup_loopmidi(True)


def setup_loopmidi(confirm):
    """Windows: help with the missing loopMIDI. Installs it with winget (after asking, in a console); the user then
    adds the two ports in its window (the ports exist only while loopMIDI runs)."""
    import winmidi
    names = " / ".join('"%s"' % n for n in winmidi.port_names(PORT))
    exe = loopmidi_exe()
    if exe is None:
        if confirm:
            ui.blank()
            answer = ui.ask(t("loopMIDI가 설치되어 있지 않습니다. 지금 설치할까요? [Y/n] ", "loopMIDI is not installed. Install it now? [Y/n] "))
            if answer.lower() in ("n", "no", "아니요", "ㄴ"):
                return
        winget = which("winget")
        if winget:
            ui.info(t("winget으로 설치합니다. 권한 창이 뜨면 허용하세요.", "Installing with winget. Allow the permission window if it appears."))
            command = [winget, "install", "--id", LOOPMIDI_ID, "-e", "--accept-package-agreements", "--accept-source-agreements"]
            if ui.events():                         # no console window: the output is not shown anyway
                r = run(command, creationflags=0x08000000 if WINDOWS else 0)
            else:
                r = run_visible(command)
            exe = loopmidi_exe() if r.returncode == 0 else None
            if exe is None:
                ui.line("warn", t("winget으로 설치하지 못했습니다. 다운로드 페이지를 엽니다.", "winget could not install it. Opening the download page."))
        if exe is None:
            open_page("https://www." + LOOPMIDI_URL)
            ui.info(t("설치한 뒤 loopMIDI를 실행하고 포트를 만드세요: ", "Install it, start loopMIDI and create the ports: ") + names)
            return
        ui.line("ok", t("loopMIDI를 설치했습니다.", "loopMIDI installed."))
    if not any("loopmidi.exe" in line.lower() for line in run(["tasklist", "/FI", "IMAGENAME eq loopMIDI.exe"]).stdout.splitlines()):
        subprocess.Popen([exe], close_fds=True)
    ui.line("ok", t("loopMIDI를 열었습니다.", "loopMIDI is open."))
    ui.info(t("loopMIDI 창에서 포트 이름에 아래를 하나씩 넣고 + 버튼을 누르세요:", "In the loopMIDI window type each name below and press the + button:"))
    ui.info(names)


def chosen_daw(args):
    return getattr(args, "daw", None) or consolename.daw()


def preflight(args, report=False):
    """Everything that must be true before a file is written, shown as one list. A person at the keyboard can fix
    what is wrong and check again; a script gets the error. With report=True the failed messages are returned
    (the setup windows ask the questions themselves)."""
    default_dirs = (args.devices_dir == DEVICES and args.surface_data == SURFACE_DATA
                    and args.music_devices == MUSIC_DEVICES)
    out_name, in_name = ("CS18AI to DAW", "CS18AI from DAW")
    checks = []
    if default_dirs and not args.dry_run and (args.command == "uninstall" or chosen_daw(args) != "mcu"):
        checks.append((
            lambda: not studio_pro_running(),
            t("Studio Pro가 종료되어 있음", "Studio Pro is closed"),
            t("Studio Pro가 켜져 있음", "Studio Pro is running"),
            [t("완전히 종료하세요. 장치 파일은 시작할 때만 읽고, 설정은 종료할 때 다시 씁니다.",
               "Quit it completely. It reads device files only at start-up and rewrites its settings on quit.")],
            None, "studio_pro",
            t("Studio Pro가 켜져 있습니다. 완전히 종료한 뒤 다시 실행하세요. 장치 파일은 시작할 때만 읽고, 설정 파일은 "
              "종료할 때 다시 쓰기 때문입니다.",
              "Studio Pro is running. Quit it completely and run this again: it reads device files only at start-up "
              "and rewrites its settings when it quits.")))
    if WINDOWS and args.command == "install" and not args.no_service and not args.dry_run:
        import winmidi
        out_name, in_name = winmidi.port_names(PORT)
        checks.append((
            lambda: not ports_missing(),
            t("loopMIDI 포트 두 개를 찾음", "loopMIDI ports found"),
            t("loopMIDI 포트가 없음", "loopMIDI ports missing"),
            [t('loopMIDI에서 이 이름 그대로 포트를 두 개 만드세요: "%s", "%s"' % (out_name, in_name),
               'In loopMIDI create two ports with exactly these names: "%s", "%s"' % (out_name, in_name)),
             t("loopMIDI 받기: " + LOOPMIDI_URL, "Get loopMIDI: " + LOOPMIDI_URL)],
            offer_loopmidi, "loopmidi",
            t('loopMIDI 포트 "%s"와 "%s"가 없습니다. loopMIDI(%s)를 설치하고 이 두 이름으로 포트를 만든 뒤 다시 실행하세요.'
              % (out_name, in_name, LOOPMIDI_URL),
              'the loopMIDI ports "%s" and "%s" were not found. Install loopMIDI (%s), create ports with exactly these '
              'names, and run this again.' % (out_name, in_name, LOOPMIDI_URL))))
    if not WINDOWS and not args.no_service and not args.dry_run:
        checks.append((
            lambda: run(["xcode-select", "-p"]).returncode == 0,
            t("Command Line Tools 있음", "Command Line Tools found"),
            t("Command Line Tools가 없음", "Command Line Tools missing"),
            [t("터미널에서 xcode-select --install 을 실행하세요.", "Run xcode-select --install in Terminal.")],
            None, "clt",
            t("Command Line Tools가 필요합니다. 'xcode-select --install'을 실행한 뒤 다시 하세요.",
              "the Command Line Tools are required. Run 'xcode-select --install' and try again.")))
    if not checks:
        return [] if report else None
    while True:
        ui.section(t("이 컴퓨터 확인", "Checking this PC"))
        failed = []
        fixes = []
        for test, ok_label, bad_label, hints, fix, check_id, message in checks:
            if test():
                ui.line("ok", ok_label, check_id)
            else:
                ui.line("bad", bad_label, check_id)
                for h in hints:
                    ui.info(h)
                failed.append(message)
                if fix:
                    fixes.append(fix)
        if report:
            return failed
        if not failed:
            return
        if not ui.interactive():
            sys.exit(" ".join(failed))
        for fix in fixes:
            fix()
        ui.blank()
        answer = ui.ask(t("해결한 뒤 Enter를 누르면 다시 확인합니다. (q: 취소) ", "Fix it, then press Enter to check again. (q to cancel) "))
        if answer.lower() in ("q", "quit", "ㅂ"):
            sys.exit(t("취소했습니다.", "Cancelled."))


def generate_device():
    """The device files ship generated. They are written again only when one is missing: an install
    disk image is read-only, and a developer who changed make_device.py runs it by hand."""
    if all(os.path.exists(os.path.join(SURFACE_SRC, f)) for f in DEVICE_FILES):
        return
    r = run([sys.executable, os.path.join(DEVICE_SRC, "make_device.py")])
    missing = [f for f in DEVICE_FILES if not os.path.exists(os.path.join(SURFACE_SRC, f))]
    if r.returncode != 0 or missing:
        fail("장치 파일을 만들지 못했습니다: %s" % (r.stderr.strip() or missing),
             "could not generate the device files: %s" % (r.stderr.strip() or missing))


def copy_device(dest, dry_run):
    """Copy the files that differ. Returns how many were (or would be) copied."""
    changed = 0
    for name in DEVICE_FILES:
        src, dst = os.path.join(SURFACE_SRC, name), os.path.join(dest, name)
        if not (os.path.exists(dst) and filecmp.cmp(src, dst, shallow=False)):
            changed += 1
            if not dry_run:
                os.makedirs(dest, exist_ok=True)
                shutil.copy2(src, dst)
    return changed


def write_mapping(data_dir, dry_run):
    """Returns the knob mapping's one-line summary, for example '675 plug-ins, 2808 assignments'."""
    import contextlib
    import io
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import fp16_map                                  # in this process: an .exe cannot run it as a script
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            fp16_map.write_cs18ai(data_dir, dry_run)
    except Exception as e:
        fail("노브 매핑을 쓰지 못했습니다: %r" % e, "could not write the knob mapping: %r" % e)
    out = buf.getvalue().strip()
    return out.splitlines()[0] if out else ""


def read_settings(path):
    raw = open(path, "rb").read()
    bom = raw.startswith(b"\xef\xbb\xbf")
    return bom, raw[3:].decode("utf-8") if bom else raw.decode("utf-8")


def write_settings(path, bom, text):
    xml.dom.minidom.parseString(text.encode("utf-8"))           # never write a file that is not XML
    backup = "%s.before-soysauce-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, backup)
    with open(path, "wb") as f:
        f.write((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    return backup


def device_block():
    from make_device import CLASS_ID
    import coremidi
    source, destination = coremidi.unique_ids(PORT)
    return CLASS_ID, (
        '\t\t\t<MusicDeviceDescription name="%s" receivePortID="Capture/%08X::%s" sendPortID="Output/%08X::%s">\n'
        '\t\t\t\t<UID x:id="modelID" uid="%s"/>\n'
        '\t\t\t\t<UID x:id="instanceID" uid="{%s}"/>\n'
        '\t\t\t</MusicDeviceDescription>\n'
        % (PORT, source, PORT, destination, PORT, CLASS_ID, str(uuid.uuid4()).upper()))


def add_device_entry(path, dry_run):
    """Add 'CS18AI' to Studio Pro's external devices. Returns (result, backup path or None) with result one of
    'added', 'present', 'nofile', 'nolist'."""
    class_id, block = device_block()
    if not os.path.exists(path):
        return "nofile", None
    bom, text = read_settings(path)
    if class_id in text:
        return "present", None
    end = text.rfind("</Attributes>")
    if end < 0:
        return "nolist", None
    line_start = text.rfind("\n", 0, end) + 1
    new = text[:line_start] + block + text[line_start:]
    backup = None if dry_run else write_settings(path, bom, new)
    return "added", backup


def remove_device_entry(path, dry_run):
    """Returns True if the entry was (or would be) removed."""
    from make_device import CLASS_ID
    if not os.path.exists(path):
        return False
    bom, text = read_settings(path)
    pattern = re.compile(r'[ \t]*<MusicDeviceDescription name="[^"]*"[^>]*>\s*<UID x:id="modelID" uid="%s"/>.*?'
                         r'</MusicDeviceDescription>\n?' % re.escape(CLASS_ID), re.S)
    new, n = pattern.subn("", text)
    if n and not dry_run:
        write_settings(path, bom, new)
    return bool(n)


def write_uninstaller():
    """A double-click uninstaller that runs the copy of this script kept with the installed program. It is
    made here, not downloaded, so macOS does not stop it the way it stops a file from the internet."""
    os.makedirs(os.path.dirname(UNINSTALLER), exist_ok=True)
    with open(UNINSTALLER, "w", encoding="utf-8") as f:
        f.write('#!/bin/sh\n# Removes SoySauce Link completely.\n'
                '/usr/bin/python3 "$HOME/Library/Application Support/SoySauce Link/app/install.py" uninstall\n'
                'code=$?\necho\necho "Press Return to close this window. / 닫으려면 Return을 누르세요."\nread _\nexit $code\n')
    os.chmod(UNINSTALLER, 0o755)


def remove_own_folder():
    """Windows cannot delete a running .exe: delete the rest now and the folder a moment after this ends."""
    for name in os.listdir(SUPPORT):
        path = os.path.join(SUPPORT, name)
        if os.path.abspath(path).lower() == os.path.abspath(sys.executable).lower():
            continue
        shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.remove(path)
    subprocess.Popen('cmd /c ping 127.0.0.1 -n 4 > nul & rmdir /s /q "%s"' % SUPPORT,
                     creationflags=0x08000000 | 0x00000008, close_fds=True)


def remove_tree(path, dry_run):
    """Returns True if the folder was (or would be) removed."""
    if os.path.exists(path):
        if not dry_run:
            shutil.rmtree(path, ignore_errors=True)
        return True
    return False


def autostart(cmd):
    r = run([sys.executable, os.path.join(MCU, "autostart.py"), cmd])
    if r.returncode != 0:
        fail("autostart.py %s가 실패했습니다: %s" % (cmd, (r.stdout + r.stderr).strip()[-300:]),
             "autostart.py %s failed: %s" % (cmd, (r.stdout + r.stderr).strip()[-300:]))
    return r.stdout


def left_for_you(args):
    name = consolename.get()
    pick = t("콘솔의 DAW 목록에서 '%s' 항목을 고르세요." % name, "In the console's DAW list, choose '%s'." % name)
    if chosen_daw(args) == "mcu":
        n = consolename.units()
        return [
            t("권한 창이 뜨면 로컬 네트워크와 이동식 볼륨 접근을 허용하세요.", "If permission windows appear, allow local network and removable volume access."),
            t("LUNA > 설정 > Controllers에서 Mackie Control을 %d개 추가하세요.\n입력과 출력은 차례대로 'SoySauce MCU 1' ~ 'SoySauce MCU %d' (Extender·Focus Module 체크는 해제, 다른 컨트롤러는 Focus Module을 체크하거나 뒤 칸에)" % (n, n),
              "LUNA > Settings > Controllers: add %d Mackie Control surfaces.\nInput and output in order: 'SoySauce MCU 1' to 'SoySauce MCU %d' (leave Extender and Focus Module unticked; another controller gets Focus Module ticked or a later slot)" % (n, n)),
            t("같은 화면에서 'Bank to selected track'을 끄세요. 켜 두면 트랙을 고를 때마다 콘솔의 트랙 배치가 바뀝니다.",
              "On the same page turn 'Bank to selected track' off, or the console's tracks move each time you select one."),
            t("콘솔의 Mixer Control은 None으로 두세요(콘솔 자체 MCU 모드와 부딪치지 않도록).",
              "Leave the console's Mixer Control at None (its own MCU mode would compete)."),
            pick,
        ]
    out_name, in_name = ("CS18AI to DAW", "CS18AI from DAW")
    if WINDOWS:
        import winmidi
        out_name, in_name = winmidi.port_names(PORT)
        return [
            t("방화벽 창이 뜨면 개인 네트워크를 허용하세요.", "If a firewall window appears, allow private networks."),
            t("Studio Pro > 환경설정 > 외부 장치에서 'PreSonus > CS18AI'를 추가하세요.\n받기 포트 '%s', 보내기 포트 '%s'" % (out_name, in_name),
              "In Studio Pro: Preferences > External Devices, add 'PreSonus > CS18AI'.\nReceive port '%s', send port '%s'" % (out_name, in_name)),
            pick,
            t("콘솔을 가로채는 다른 브리지나 데몬이 있으면 끄세요.", "Turn off any other bridge or daemon that takes the console."),
            t("loopMIDI가 로그인할 때 자동으로 켜지도록 설정하세요. 포트는 loopMIDI가 실행 중일 때만 있습니다.",
              "Set loopMIDI to start when you log in. The ports exist only while loopMIDI runs."),
        ]
    device = (t("Studio Pro > 환경설정 > 외부 장치에서 'PreSonus > CS18AI'를 추가하세요.\n받기·보내기 포트는 둘 다 'CS18AI'",
                "In Studio Pro: Preferences > External Devices, add 'PreSonus > CS18AI'.\nUse 'CS18AI' for both ports")
              if args.no_device_entry else
              t("Studio Pro > 환경설정 > 외부 장치에 'CS18AI'가 있는지 확인하세요.\n없으면 'PreSonus > CS18AI'를 추가하고 포트는 'CS18AI'",
                "In Studio Pro: Preferences > External Devices, check that 'CS18AI' is listed.\nIf not, add 'PreSonus > CS18AI' with both ports 'CS18AI'"))
    return [
        t("권한 창이 뜨면 로컬 네트워크와 이동식 볼륨 접근을 허용하세요.", "If permission windows appear, allow local network and removable volume access."),
        device,
        pick,
        t("콘솔을 가로채는 다른 브리지나 데몬이 있으면 끄세요.", "Turn off any other bridge or daemon that takes the console."),
    ]


def install(args):
    check_system(args)
    luna = chosen_daw(args) == "mcu"
    if luna and WINDOWS:
        fail("LUNA 연동은 macOS에서만 쓸 수 있습니다.", "The LUNA connection is for macOS only.")
    ui.title(t("StudioLive CS18AI와 LUNA를 연결합니다", "Connects the StudioLive CS18AI to LUNA") if luna else
             t("StudioLive CS18AI와 Studio Pro 8을 연결합니다", "Connects the StudioLive CS18AI to Studio Pro 8"))
    preflight(args)
    if not args.dry_run:                            # before the bridge starts: it reads these then
        if args.daw is not None or args.mcu_units is not None:
            consolename.save_daw(chosen_daw(args), args.mcu_units)
        if args.name is not None:
            consolename.save(args.name)
    ui.section(t("설치 (미리보기)" if args.dry_run else "설치", "Installing (preview)" if args.dry_run else "Installing"))
    dry = args.dry_run

    not_for_luna = t("LUNA에는 필요 없음", "not needed for LUNA")
    ui.step(1, 4, t("장치 파일", "Device files"))
    if luna:
        ui.done(not_for_luna, "skip")
    else:
        generate_device()
        n = copy_device(args.devices_dir, dry)
        ui.done(t("%d개 복사" % n, "%d copied" % n) if n and not dry else
                t("%d개 복사 예정" % n, "%d to copy" % n) if n else t("최신 상태", "up to date"))

    ui.step(2, 4, t("노브 매핑", "Knob mapping"))
    if luna:
        ui.done(not_for_luna, "skip")
    else:
        if not dry:
            os.makedirs(args.surface_data, exist_ok=True)
        summary = write_mapping(args.surface_data, dry)
        if summary.startswith("0 plug-ins"):
            ui.done(t("콘솔의 노브 배치 데이터를 못 찾음", "console knob layout not found"), "warn")
            ui.info(t("PreSonus UCNET Remote가 필요합니다. 없으면 플러그인 노브가 동작하지 않습니다.",
                      "PreSonus UCNET Remote is needed. Without it plug-in knobs do not work."))
        else:
            ui.done(summary)

    ui.step(3, 4, t("Studio Pro 장치", "Studio Pro device"))
    if luna:
        ui.done(not_for_luna, "skip")
    elif WINDOWS:
        ui.done(t("직접 추가 (아래 안내)", "add by hand (see below)"), "skip")
    elif args.no_device_entry:
        ui.done(t("건너뜀, 직접 추가", "skipped, add by hand"), "skip")
    else:
        result, backup = add_device_entry(args.music_devices, dry)
        if result == "added":
            ui.done(t("CS18AI 추가 예정", "CS18AI to add") if dry else t("CS18AI 추가", "CS18AI added"))
            if backup:
                ui.info(t("설정 백업: ", "settings backup: ") + backup)
        elif result == "present":
            ui.done(t("이미 있음", "already there"))
        elif result == "nofile":
            ui.done(t("설정 파일 없음", "settings file not found"), "warn")
            ui.info(t("Studio Pro를 한 번 실행한 뒤 다시 하거나, 외부 장치를 직접 추가하세요.",
                      "Run Studio Pro once and try again, or add the device by hand."))
        else:
            ui.done(t("장치 목록을 못 찾음", "device list not found"), "warn")
            ui.info(t("외부 장치를 직접 추가하세요.", "Add the device by hand."))

    label = t("로그인 시 시작", "Start at login") if WINDOWS else t("메뉴 막대 앱", "Menu bar app")
    ui.step(4, 4, label)
    if args.no_service or dry:
        ui.done(t("건너뜀", "skipped"), "skip")
    elif WINDOWS:
        import winservice
        winservice.stop()
        dest = winservice.install_program(ROOT)
        winservice.register()
        bat = winservice.write_uninstaller(os.path.join(dest, "install.py"))
        winservice.start()
        ui.done(t("실행 중", "running"))
        ui.info(t("프로그램: ", "program: ") + dest)
        ui.info(t("제거 파일: ", "uninstaller: ") + bat)
    else:
        autostart("install")
        write_uninstaller()
        ui.done(t("실행 중", "running"))
        ui.info(t("제거 바로가기: ", "uninstaller: ") + UNINSTALLER)

    if dry:
        ui.section(t("미리보기였습니다. 아무것도 바꾸지 않았습니다.", "Preview only: nothing was changed."))
        return
    ui.section(t("설치했습니다. 남은 일입니다.", "Installed. What is left for you:"))
    ui.numbered(left_for_you(args))
    ui.blank()


def uninstall(args):
    check_system(args)
    ui.title(t("프로그램, 로그인 항목, Studio Pro 장치를 제거합니다", "Removes the program, login item and Studio Pro device"))
    preflight(args)
    if not args.yes and not args.dry_run and not ui.events() and sys.stdin.isatty():
        ui.section(t("다음을 모두 지웁니다", "This will remove"))
        ui.line("skip", t("프로그램, 로그인 항목, 설정, 로그", "the program, login item, settings and logs"))
        ui.line("skip", t("Studio Pro의 CS18AI 장치와 노브 매핑", "Studio Pro's CS18AI device and knob mapping"))
        ui.blank()
        if ui.ask(t("제거할까요? [y/N] ", "Remove everything? [y/N] ")).lower() not in ("y", "yes", "예", "네", "ㅇ"):
            sys.exit(t("취소했습니다.", "Cancelled."))
    dry = args.dry_run
    ui.section(t("제거 (미리보기)" if dry else "제거", "Removing (preview)" if dry else "Removing"))
    # Studio Pro's files first: the program copy this script may be running from goes away in the last steps
    ui.step(1, 3, "Studio Pro")
    gone = []
    if not args.no_device_entry and not WINDOWS and remove_device_entry(args.music_devices, dry):
        gone.append(t("장치", "device"))
    files = 0
    for name in DEVICE_FILES:
        path = os.path.join(args.devices_dir, name)
        if os.path.exists(path):
            files += 1
            if not dry:
                os.remove(path)
    if files:
        gone.append(t("장치 파일 %d개" % files, "%d device files" % files))
    path = os.path.join(args.surface_data, MAPPING)
    if os.path.exists(path):
        gone.append(t("노브 매핑", "knob mapping"))
        if not dry:
            os.remove(path)
    ui.done(", ".join(gone) if gone else t("남은 것 없음", "nothing left"), "ok" if gone else "skip")

    ui.step(2, 3, t("로그인 시 시작", "Start at login") if WINDOWS else t("메뉴 막대 앱", "Menu bar app"))
    if args.no_service or dry:
        ui.done(t("건너뜀", "skipped"), "skip")
    elif WINDOWS:
        import winservice
        winservice.stop()
        winservice.unregister()
        ui.done(t("멈추고 등록 해제", "stopped and unregistered"))
    else:
        autostart("uninstall")
        ui.done(t("멈추고 제거", "stopped and removed"))

    ui.step(3, 3, t("설정과 로그", "Settings and logs"))
    removed = []
    if WINDOWS and FROZEN and sys.executable.lower().startswith(SUPPORT.lower()) and not dry:
        remove_own_folder()                          # this very .exe lives in it: leave after it ends
        removed.append(t("프로그램 폴더(창을 닫은 뒤 마무리)", "program folder (finished after this window closes)"))
    elif remove_tree(SUPPORT, dry):
        removed.append(t("설정", "settings"))
    if not args.keep_logs and not (WINDOWS and os.path.commonpath([LOGS, SUPPORT]) == SUPPORT) and remove_tree(LOGS, dry):
        removed.append(t("로그", "logs"))
    if not WINDOWS and os.path.exists(UNINSTALLER):
        removed.append(t("제거 바로가기", "uninstaller shortcut"))
        if not dry:
            os.remove(UNINSTALLER)
    ui.done(", ".join(removed) if removed else t("남은 것 없음", "nothing left"), "ok" if removed else "skip")

    if dry:
        ui.section(t("미리보기였습니다. 아무것도 지우지 않았습니다.", "Preview only: nothing was removed."))
        return
    ui.section(t("제거했습니다.", "Removed."))
    ui.info(t("Studio Pro 설정 백업(MusicDevices.settings.before-soysauce-…)은 남겨 두었습니다.",
              "The backups of Studio Pro's settings (MusicDevices.settings.before-soysauce-...) are kept."))
    ui.info(t("콘솔의 DAW 목록에 SoySauce Link가 잠시 남아 있을 수 있습니다.", "The console may list SoySauce Link for a moment."))
    ui.blank()


def check(args):
    """Only the list of what must be true before installing. Exit code 1 when something is not."""
    check_system(args)
    ui.title(t("설치 전 점검", "Before installing"))
    failed = preflight(args, report=True)
    if failed:
        sys.exit(1)


def loopmidi(args):
    """Windows: install loopMIDI if it is missing (winget, else its download page) and open it."""
    if not WINDOWS:
        sys.exit(t("Windows 전용입니다.", "Windows only."))
    ui.title(t("loopMIDI 준비", "Getting loopMIDI ready"))
    setup_loopmidi(False)


def status(args):
    generate_device()
    ui.emit("state", installed=installed(args), name=consolename.get(), default_name=consolename.default(),
            daw=consolename.daw(), mcu_units=consolename.units())
    ui.title(t("현재 상태", "Current state"))
    if consolename.daw() == "mcu":
        ui.section("LUNA")
        ui.line("ok", t("Mackie Control %d개로 연결" % consolename.units(), "connects as %d Mackie Control surfaces" % consolename.units()))
        ui.section(t("메뉴 막대 앱", "Menu bar app"))
        r = run([sys.executable, os.path.join(MCU, "autostart.py"), "status"])
        for text in (r.stdout + r.stderr).strip().splitlines():
            ui.info(text.strip())
        ui.blank()
        return
    ui.section(t("Studio Pro", "Studio Pro"))
    outdated = []
    for name in DEVICE_FILES:
        dst = os.path.join(args.devices_dir, name)
        if not os.path.exists(dst):
            outdated.append(("bad", name, t("없음", "missing")))
        elif not filecmp.cmp(os.path.join(SURFACE_SRC, name), dst, shallow=False):
            outdated.append(("warn", name, t("오래됨", "outdated")))
    if outdated:
        for state, name, text in outdated:
            ui.line(state, "%s: %s" % (name, text))
    else:
        ui.line("ok", t("장치 파일 %d개 최신" % len(DEVICE_FILES), "%d device files up to date" % len(DEVICE_FILES)))
    ui.line("ok" if os.path.exists(os.path.join(args.surface_data, MAPPING)) else "bad",
            t("노브 매핑", "Knob mapping") + ": " + (t("있음", "present") if os.path.exists(os.path.join(args.surface_data, MAPPING)) else t("없음", "missing")))
    if WINDOWS:
        import winservice
        ui.section(t("브리지", "Bridge"))
        ui.line("ok" if winservice.registered() else "bad",
                t("로그인 시 시작: ", "Starts at login: ") + (t("예", "yes") if winservice.registered() else t("아니요", "no")))
        ui.line("ok" if winservice.running() else "bad",
                t("실행 중: ", "Running: ") + ("pid %s" % winservice.pid() if winservice.running() else t("아니요", "no")))
        ui.line("ok" if os.path.isdir(winservice.app_dir()) else "bad",
                t("프로그램 복사: ", "Program copy: ") + (winservice.app_dir() if os.path.isdir(winservice.app_dir()) else t("없음", "missing")))
        try:
            ui.info(open(winservice.status_file(), encoding="utf-8").read().strip())
        except OSError:
            pass
        ui.blank()
        return
    entry = os.path.exists(args.music_devices) and device_block()[0] in read_settings(args.music_devices)[1]
    ui.line("ok" if entry else "bad", t("외부 장치 CS18AI: ", "External device CS18AI: ") + (t("있음", "present") if entry else t("없음", "missing")))
    ui.section(t("메뉴 막대 앱", "Menu bar app"))
    r = run([sys.executable, os.path.join(MCU, "autostart.py"), "status"])
    for text in (r.stdout + r.stderr).strip().splitlines():
        ui.info(text.strip())
    ui.blank()


def installed(args=None):
    """True when the device files are in Studio Pro's folder (for the menu's one-line state); with LUNA chosen,
    when the program copy is there."""
    if consolename.daw() == "mcu":
        return os.path.isdir(os.path.join(SUPPORT, "app"))
    folder = args.devices_dir if args is not None else DEVICES
    return all(os.path.exists(os.path.join(folder, f)) for f in DEVICE_FILES)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Install SoySauce Link")
    ap.add_argument("command", choices=("install", "uninstall", "status", "check", "loopmidi"))
    ap.add_argument("--dry-run", action="store_true", help="show what would be done, change nothing")
    ap.add_argument("--no-service", action="store_true", help="skip the menu bar app and login item")
    ap.add_argument("--devices-dir", default=DEVICES)
    ap.add_argument("--surface-data", default=SURFACE_DATA)
    ap.add_argument("--music-devices", default=MUSIC_DEVICES)
    ap.add_argument("--no-device-entry", action="store_true", help="do not touch Studio Pro's external device list")
    ap.add_argument("--yes", action="store_true", help="uninstall without asking")
    ap.add_argument("--keep-logs", action="store_true", help="uninstall but keep the log folder")
    ap.add_argument("--daw", choices=consolename.DAWS, default=None, help="studiopro, or mcu (a Mackie Control surface, for LUNA)")
    ap.add_argument("--mcu-units", type=int, default=None, help="Mackie Control units for --daw mcu (8 tracks each, up to 6)")
    ap.add_argument("--name", default=None, help="the name the console's DAW list shows for this computer (empty: the default)")
    ap.add_argument("--json", action="store_true", help="report as JSON lines, for the setup window; asks nothing")
    args = ap.parse_args(argv)
    if args.json:
        ui.use_events()
    {"install": install, "uninstall": uninstall, "status": status, "check": check, "loopmidi": loopmidi}[args.command](args)


if __name__ == "__main__":
    ui.init()
    sys.exit(ui.guarded(main))
