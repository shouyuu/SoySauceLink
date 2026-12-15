#!/usr/bin/env python3
"""Build the disk image people download: SoySauceLink-<version>.dmg

    python3 tools/make_dmg.py [--out DIR] [--version 1.0] [--allow-missing-license]

The image holds one app, "SoySauce Link Setup.app", and a short read-me. The app is a window (mcu/setup-app/setup.m,
compiled here as a universal binary and ad-hoc signed: the user's Mac may have no compiler yet). It carries the
release folder (built by make_release.py, with its private-value check) in its Resources and runs install.py
for the window. Setup.command next to it opens the same thing as a menu in Terminal. The installer copies what it needs to the user's folders, so the image can stay read-only.
Nothing is signed or notarized: the first time, macOS asks the user to open the app with right click > Open.

With `pip install dmgbuild pillow` the image gets a window layout, a background and a volume icon; without them it
is a plain image with the same contents.
"""
import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_release  # noqa: E402

VOLUME = "SoySauce Link"
PAYLOAD = "SoySauceLink"
APP = "SoySauce Link Setup.app"

SETUP_COMMAND = """#!/bin/sh
cd "$(dirname "$0")/{payload}" || exit 1
/usr/bin/python3 soysauce.py menu
"""

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleName</key><string>SoySauce Link Setup</string>
	<key>CFBundleDisplayName</key><string>SoySauce Link Setup</string>
	<key>CFBundleIdentifier</key><string>com.soysauce.link.setup</string>
	<key>CFBundleExecutable</key><string>setup</string>
	<key>CFBundleIconFile</key><string>AppIcon</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>{version}</string>
	<key>CFBundleVersion</key><string>{version}</string>
	<key>LSMinimumSystemVersion</key><string>11.0</string>
	<key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
"""

README = """SoySauce Link {version}
=======================

English
-------
Before you start: quit Fender Studio Pro, and install the Command Line Tools if you have not
("xcode-select --install" in Terminal).

1. Open "SoySauce Link Setup" and press Install.
   macOS may refuse because the app is not signed. Open it once and close the message, then go to
   System Settings > Privacy & Security and press "Open Anyway" (macOS 14 or older: right-click the app, choose Open). (Or, before opening the
   downloaded .dmg: xattr -d com.apple.quarantine ~/Downloads/SoySauceLink-{version}.dmg)
2. Allow local network access when asked.
3. Start Studio Pro and check that Preferences > External Devices lists "CS18AI".
4. On the console, select this Mac's entry in the DAW list ("SoySauce Mac" unless you changed the name in the setup window).

To remove it completely, quit Studio Pro, open "SoySauce Link Setup" and press Uninstall
(after installing, a copy of the uninstaller is also in ~/Applications).
If the app does not open, run this in Terminal instead:

  /usr/bin/python3 "/Volumes/{volume}/{app}/Contents/Resources/{payload}/install.py" install

Details: README.md and docs/how-it-works.md inside the app's SoySauceLink folder (Show Package Contents),
or on the project page.
Unofficial project, not affiliated with PreSonus or Fender. License: MIT (LICENSE and NOTICE.md in the SoySauceLink folder).

한국어
------
시작하기 전에 Fender Studio Pro를 종료하고, Command Line Tools가 없다면 설치하세요
(터미널에서 "xcode-select --install").

1. "SoySauce Link Setup"을 열고 설치를 누릅니다.
   서명되지 않은 앱이라 macOS가 막을 수 있습니다. 한 번 열어 보고 메시지를 닫은 뒤, 시스템 설정 > 개인정보 보호 및 보안에서
   "그래도 열기"를 누르세요(macOS 14 이하: 앱을 우클릭해서 열기). (또는 내려받은
   .dmg를 열기 전에: xattr -d com.apple.quarantine ~/Downloads/SoySauceLink-{version}.dmg)
2. 로컬 네트워크 접근을 묻는 창이 뜨면 허용합니다.
3. Studio Pro를 켜고 환경설정 > 외부 장치에 "CS18AI"가 있는지 확인합니다.
4. 콘솔에서 DAW 목록에서 이 Mac의 항목("SoySauce Mac", 설치 창에서 바꿨다면 그 이름)을 선택합니다.

완전히 제거하려면 Studio Pro를 종료하고 "SoySauce Link Setup"을 열어 제거를 누르세요
(설치 후에는 ~/Applications에도 제거용 파일이 있습니다).
앱이 열리지 않으면 터미널에서 아래 명령을 대신 실행하세요.

  /usr/bin/python3 "/Volumes/{volume}/{app}/Contents/Resources/{payload}/install.py" install

자세한 내용: 앱 안의 SoySauceLink 폴더(패키지 내용 보기)에 있는 README.ko.md, docs/how-it-works.ko.md, 또는 프로젝트 페이지.
PreSonus, Fender와 관계없는 비공식 프로젝트입니다. 라이선스: MIT(SoySauceLink 폴더의 LICENSE, NOTICE.md).
"""


def compile_setup(output):
    """The setup window: universal (Apple silicon and Intel), macOS 11 or newer."""
    source = os.path.join(make_release.ROOT, "mcu", "setup-app", "setup.m")
    subprocess.run(["/usr/bin/clang", "-fobjc-arc", "-O2", "-Wall", "-Wno-deprecated-declarations", "-mmacosx-version-min=11.0",
                    "-arch", "arm64", "-arch", "x86_64", "-framework", "Cocoa", "-o", output, source], check=True)


def build_app(stage, release, version):
    app = os.path.join(stage, APP)
    contents = os.path.join(app, "Contents")
    res = os.path.join(contents, "Resources")
    os.makedirs(os.path.join(contents, "MacOS"))
    os.makedirs(res)
    compile_setup(os.path.join(contents, "MacOS", "setup"))
    shutil.copytree(release, os.path.join(res, PAYLOAD))
    icon = os.path.join(make_release.ROOT, "mcu", "app-assets", "AppIcon.icns")
    if os.path.exists(icon):
        shutil.copy2(icon, os.path.join(res, "AppIcon.icns"))
    command = os.path.join(res, "Setup.command")
    with open(command, "w", encoding="utf-8") as f:
        f.write(SETUP_COMMAND.format(payload=PAYLOAD))
    os.chmod(command, 0o755)
    with open(os.path.join(contents, "Info.plist"), "w", encoding="utf-8") as f:
        f.write(INFO_PLIST.format(version=version))
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", app], check=True, capture_output=True)
    return app


def background(path):
    """The picture behind the icons (640x380, and a 2x one for retina screens, joined as a .tiff). None without Pillow."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    font = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
    if not os.path.exists(font):
        return None
    images = []
    for scale in (1, 2):
        im = Image.new("RGB", (640 * scale, 380 * scale), (243, 244, 246))
        d = ImageDraw.Draw(im)

        def f(size, bold=False):
            return ImageFont.truetype(font, size * scale, index=6 if bold else 0)
        d.text((40 * scale, 34 * scale), "SoySauce Link", font=f(30, True), fill=(28, 28, 30))
        d.text((40 * scale, 78 * scale), "Open SoySauce Link Setup to install or remove.", font=f(15), fill=(92, 94, 100))
        d.text((40 * scale, 100 * scale), "SoySauce Link Setup을 열어 설치하거나 제거하세요.", font=f(15), fill=(92, 94, 100))
        d.text((40 * scale, 340 * scale), "If macOS blocks the app the first time, see README.txt.   처음 열 때 막히면 README.txt를 보세요.",
               font=f(12), fill=(130, 132, 138))
        name = "%s@%dx.png" % (os.path.splitext(path)[0], scale)
        im.save(name)
        images.append(name)
    subprocess.run(["tiffutil", "-cathidpicheck", images[0], images[1], "-out", path], check=True, capture_output=True)
    for name in images:
        os.remove(name)
    return path


SETTINGS = """
import os
app, readme = defines["app"], defines["readme"]
background = defines.get("background")
icon = defines.get("icon")
format = "UDZO"
filesystem = "HFS+"
files = [app, readme]
symlinks = {}
icon_size = 112
text_size = 13
window_rect = ((200, 140), (640, 410))
default_view = "icon-view"
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
icon_locations = {os.path.basename(app): (190, 225), os.path.basename(readme): (450, 225)}
"""


def make_image(stage, dmg, bg, icon):
    """The pretty image with dmgbuild when it is there, else a plain one. Returns how it was made."""
    try:
        import dmgbuild  # noqa: F401
        have = True
    except ImportError:
        have = False
    if have:
        settings = os.path.join(stage, "..", "dmg-settings.py")
        with open(settings, "w", encoding="utf-8") as f:
            f.write(SETTINGS)
        defines = ["-D", "app=" + os.path.join(stage, APP), "-D", "readme=" + os.path.join(stage, "README.txt")]
        if bg:
            defines += ["-D", "background=" + bg]
        if icon and os.path.exists(icon):
            defines += ["-D", "icon=" + icon]
        r = subprocess.run([sys.executable, "-m", "dmgbuild", "-s", settings] + defines + [VOLUME, dmg],
                           capture_output=True, text=True)
        os.remove(settings)
        if r.returncode == 0:
            return "dmgbuild"
        print("dmgbuild failed, making a plain image: " + (r.stdout + r.stderr).strip()[-300:])
    subprocess.run(["hdiutil", "create", "-volname", VOLUME, "-srcfolder", stage, "-fs", "HFS+", "-format", "UDZO",
                    "-ov", dmg], check=True, capture_output=True)
    return "hdiutil"


def main():
    ap = argparse.ArgumentParser(description="Build the .dmg")
    ap.add_argument("--out", default=os.path.join(make_release.ROOT, "dist"))
    ap.add_argument("--version", default="1.0.2")
    ap.add_argument("--allow-missing-license", action="store_true", help="for a trial build only")
    args = ap.parse_args()
    if sys.platform != "darwin":
        sys.exit("hdiutil is needed: build the image on a Mac")
    os.makedirs(args.out, exist_ok=True)
    release = make_release.build(args.out, args.version, args.allow_missing_license)
    stage = os.path.join(args.out, "dmg-stage")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    build_app(stage, release, args.version)
    with open(os.path.join(stage, "README.txt"), "w", encoding="utf-8") as f:
        f.write(README.format(version=args.version, volume=VOLUME, payload=PAYLOAD, app=APP))
    dmg = os.path.join(args.out, "SoySauceLink-%s.dmg" % args.version)
    if os.path.exists(dmg):
        os.remove(dmg)
    bg = background(os.path.join(args.out, "dmg-background.tiff"))
    how = make_image(stage, dmg, bg, os.path.join(make_release.ROOT, "mcu", "app-assets", "AppIcon.icns"))
    subprocess.run(["hdiutil", "verify", dmg], check=True, capture_output=True)
    shutil.rmtree(stage)
    if bg and os.path.exists(bg):
        os.remove(bg)
    shutil.rmtree(release, ignore_errors=True)
    print("%s  (%.1f MB, %s)" % (dmg, os.path.getsize(dmg) / 1e6, how))


if __name__ == "__main__":
    main()
