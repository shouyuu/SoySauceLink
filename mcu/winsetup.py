"""The setup window of the Windows program (tkinter), the counterpart of mcu/setup-app/setup.m on the Mac.

It installs nothing itself: it runs install.py's functions in a thread and draws the events they report
(mcu/ui.py). It asks every question itself; the installer never waits for an answer.

    SoySauceLink-Setup.exe                 the window
    SoySauceLink-Setup.exe --snapshot DIR  draws every screen with sample events and saves them as PNG files
"""
import os
import queue
import sys
import threading

if not getattr(sys, "frozen", False):                          # from source: install.py is one folder up
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import consolename  # noqa: E402
import ui  # noqa: E402

W, H = 480, 600
BG, INK, SECOND, LINE = "#ffffff", "#1b1b1b", "#6a6a6a", "#d9d9d9"
ACCENT, ACCENT_HOVER = "#005fb8", "#004a91"
COLORS = {"ok": "#1b9e4b", "warn": "#c77700", "bad": "#d13438", "skip": "#a0a0a0"}
GLYPH = {"ok": "✓", "warn": "!", "bad": "✕", "skip": "–"}
t = ui.t


def build_classes(tk):
    class Button(tk.Label):
        """A flat button: a filled one for the main action, an outlined one for the rest."""
        def __init__(self, parent, text, command, primary, font, scale):
            self.primary, self.command, self.enabled = primary, command, True
            super().__init__(parent, text=text, font=font, cursor="hand2", padx=int(22 * scale), pady=int(8 * scale),
                             bg=ACCENT if primary else BG, fg="#ffffff" if primary else INK,
                             highlightthickness=1, highlightbackground=ACCENT if primary else "#bdbdbd")
            self.bind("<Button-1>", lambda e: self.enabled and self.command())
            self.bind("<Enter>", lambda e: self.configure(bg=ACCENT_HOVER if self.primary else "#f0f0f0"))
            self.bind("<Leave>", lambda e: self.configure(bg=ACCENT if self.primary else BG))
    return Button


class Window:
    def __init__(self, tk, snapshot=False):
        self.tk = tk
        self.root = tk.Tk()
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        s = self.s
        self.root.title("SoySauce Link Setup")
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        x, y = (self.root.winfo_screenwidth() - s(W)) // 2, (self.root.winfo_screenheight() - s(H)) // 3
        self.root.geometry("%dx%d+%d+%d" % (s(W), s(H), x, y))
        family = "Malgun Gothic" if ui.KO else "Segoe UI"
        if sys.platform != "win32":
            family = "Helvetica"
        self.f = lambda size, bold=False: (family, -s(size), "bold" if bold else "normal")
        self.Button = build_classes(tk)
        self.events = queue.Queue()
        self.details, self.left, self.notes, self.error, self.last_step = [], [], [], None, ""
        self.removing = False
        self.spinners = []
        self.step_row = None
        icon = self.here("icon-144.png" if self.scale >= 1.4 else "icon-72.png")
        try:
            self.icon = tk.PhotoImage(file=icon) if icon else None
        except Exception:                                     # an old Tk without PNG support: no picture, still works
            self.icon = None
        try:
            self.root.iconphoto(True, tk.PhotoImage(file=self.here("icon-72.png")))
            ico = self.here("app.ico")
            if ico and sys.platform == "win32":
                self.root.iconbitmap(ico)
        except Exception:
            pass
        self.header = tk.Frame(self.root, bg=BG)
        self.header.pack(fill="x", pady=(s(34), 0))
        self.icon_label = tk.Label(self.header, image=self.icon, bg=BG)
        self.icon_label.pack()
        self.title = tk.Label(self.header, font=self.f(24, True), bg=BG, fg=INK)
        self.title.pack(pady=(s(12), 0))
        self.subtitle = tk.Label(self.header, font=self.f(13), bg=BG, fg=SECOND, wraplength=s(W - 72), justify="center")
        self.subtitle.pack(pady=(s(4), 0))
        self.footer = tk.Frame(self.root, bg=BG)
        self.footer.pack(side="bottom", fill="x", padx=s(36), pady=(s(10), s(26)))
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=s(36), pady=(s(22), 0))
        self.root.after(40, self.pump)

    def s(self, v):
        return int(round(v * self.scale))

    def here(self, name):
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
        for p in (os.path.join(base, name), os.path.join(base, "app-assets", name), os.path.join(base, "mcu", "app-assets", name),
                  os.path.join(os.path.dirname(os.path.abspath(__file__)), "app-assets", name)):
            if os.path.exists(p):
                return p
        return None

    # ------------------------------------------------------------ building blocks
    def clear(self):
        for w in list(self.body.winfo_children()) + list(self.footer.winfo_children()):
            w.destroy()
        self.spinners, self.step_row = [], None

    def head(self, title, sub=None):
        self.title.configure(text=title)
        self.subtitle.configure(text=sub or "")

    def text(self, parent, s, size=13, bold=False, color=INK, width=None):
        return self.tk.Label(parent, text=s, font=self.f(size, bold), bg=BG, fg=color, justify="left", anchor="w",
                             wraplength=self.s(width or (W - 72)))

    def badge(self, parent, state):
        n = self.s(20)
        c = self.tk.Canvas(parent, width=n, height=n, bg=BG, highlightthickness=0)
        c.create_oval(1, 1, n - 2, n - 2, fill=COLORS[state], outline=COLORS[state])
        c.create_text(n // 2, n // 2 - 1, text=GLYPH[state], fill="#ffffff", font=self.f(11, True))
        return c

    def spinner(self, parent):
        n = self.s(20)
        c = self.tk.Canvas(parent, width=n, height=n, bg=BG, highlightthickness=0)
        c.angle = 0
        self.spinners.append(c)
        return c

    def tick(self):
        for c in list(self.spinners):
            try:
                c.delete("all")
                n = self.s(20)
                c.create_oval(2, 2, n - 2, n - 2, outline=LINE, width=2)
                c.create_arc(2, 2, n - 2, n - 2, start=-c.angle, extent=90, style="arc", outline=ACCENT, width=2)
                c.angle = (c.angle + 24) % 360
            except Exception:
                self.spinners.remove(c)

    def row(self):
        r = self.tk.Frame(self.body, bg=BG)
        r.pack(fill="x", pady=(self.s(4), 0))
        return r

    def heading(self, s):
        self.text(self.body, s, 13, True).pack(fill="x", pady=(self.s(14), self.s(2)))

    def line(self, state, s):
        r = self.row()
        self.badge(r, state).pack(side="left", anchor="n", padx=(0, self.s(10)))
        self.text(r, s, 13, width=W - 72 - 32).pack(side="left", fill="x")

    def info(self, s):
        r = self.tk.Frame(self.body, bg=BG)
        r.pack(fill="x", pady=(self.s(1), 0))
        self.text(r, s, 12, color=SECOND, width=W - 72 - 32).pack(side="left", padx=(self.s(30), 0))

    def step(self, label):
        r = self.row()
        sp = self.spinner(r)
        sp.pack(side="left", anchor="n", padx=(0, self.s(10)))
        self.text(r, label, 13, True, width=150).pack(side="left", anchor="n")
        result = self.text(r, "", 12, color=SECOND, width=W - 72 - 32 - 160)
        result.pack(side="left", anchor="n", padx=(self.s(8), 0))
        self.step_row = (r, sp, result)

    def finish_step(self, s, state):
        if not self.step_row:
            return
        r, sp, result = self.step_row
        if sp in self.spinners:
            self.spinners.remove(sp)
        sp.destroy()
        b = self.badge(r, state)
        b.pack(side="left", anchor="n", padx=(0, self.s(10)), before=r.winfo_children()[0] if r.winfo_children() else None)
        result.configure(text=s or "", fg=COLORS["warn"] if state == "warn" else SECOND)
        self.step_row = None

    def number(self, n, item):
        parts = item.split("\n")
        r = self.row()
        self.text(r, str(n), 13, True, SECOND, width=20).pack(side="left", anchor="n", padx=(0, self.s(10)))
        col = self.tk.Frame(r, bg=BG)
        col.pack(side="left", fill="x")
        self.text(col, parts[0], 13, width=W - 72 - 32).pack(fill="x")
        for d in parts[1:]:
            self.text(col, d, 12, color=SECOND, width=W - 72 - 32).pack(fill="x")

    def buttons(self, *specs):
        for text, command, primary in reversed(specs):
            self.Button(self.footer, text, command, primary, self.f(13, primary), self.scale).pack(side="right", padx=(self.s(10), 0))

    # ------------------------------------------------------------ events
    def handle(self, e):
        k = e.get("t")
        if k == "section":
            self.heading(e["text"])
        elif k == "line":
            self.line(e["state"], e["text"])
            if e["state"] == "warn":
                self.notes.append(e["text"])
        elif k == "info":
            self.info(e["text"])
        elif k == "step":
            self.last_step = e["label"]
            self.step(e["label"])
        elif k == "done":
            self.finish_step(e["text"], e["state"])
            if e["state"] == "warn":
                self.notes.append("%s: %s" % (self.last_step, e["text"]))
        elif k == "numbered":
            self.left = list(e["items"])
        elif k == "error":
            self.error = e["text"]

    def pump(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "event":
                    self.details.append(str(payload))
                    if payload.get("t") == "result":
                        self.done_callback(payload.get("code", 1))
                    else:
                        self.handle(payload)
        except queue.Empty:
            pass
        self.tick()
        self.root.after(60, self.pump)

    def run(self, argv, done):
        """Run install.main(argv) in a thread; its events come back through the queue."""
        import install
        self.done_callback = done
        self.error = None

        def work():
            ui.use_events(lambda event: self.events.put(("event", event)))
            ui.guarded(install.main, argv)

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ screens
    def home(self):
        import install
        self.clear()
        installed = install.installed()
        self.head("SoySauce Link", t("StudioLive CS18AI를 Studio Pro 8과 연결합니다", "Use Studio Pro 8 with the StudioLive CS18AI"))
        r = self.row()
        self.badge(r, "ok" if installed else "skip").pack(side="left", padx=(0, self.s(10)))
        self.text(r, t("설치되어 있습니다", "Installed") if installed else t("설치되어 있지 않습니다", "Not installed"), 13, True).pack(side="left")
        self.text(self.body, t("시작하기 전에 Studio Pro를 종료해 주세요. 설치하면 Studio Pro에 CS18AI 장치가 추가되고, 콘솔 연결을 유지하는 프로그램이 로그인할 때 시작됩니다. loopMIDI가 필요합니다.",
                               "Before you start, quit Studio Pro. The installer adds the CS18AI device to Studio Pro and a program that keeps the console connected and starts when you log in. loopMIDI is needed."),
                  13, color=SECOND).pack(fill="x", pady=(self.s(14), 0))
        self.text(self.body, t("콘솔에 표시되는 이름", "Name on the console"), 12, True).pack(fill="x", pady=(self.s(20), self.s(5)))
        self.name_var = self.tk.StringVar(value=consolename.get())
        entry = self.tk.Entry(self.body, textvariable=self.name_var, font=self.f(14), relief="flat", bd=0, bg=BG, fg=INK,
                              insertbackground=INK, highlightthickness=1, highlightbackground="#bdbdbd", highlightcolor=ACCENT)
        entry.pack(fill="x", ipady=self.s(7))
        self.hint = self.text(self.body, "", 12, color=SECOND)
        self.hint.pack(fill="x", pady=(self.s(5), 0))
        self.name_var.trace_add("write", lambda *a: self.name_changed())
        self.name_changed()
        specs = [(t("다시 설치", "Reinstall") if installed else t("설치", "Install"), self.install, True)]
        if installed:
            specs.insert(0, (t("제거", "Uninstall"), self.ask_remove, False))
        self.buttons(*specs)

    def name_changed(self):
        v = self.name_var.get()
        if len(v) > consolename.LIMIT:
            self.name_var.set(v[:consolename.LIMIT])
            return
        cut = len(v) > consolename.SHOWN
        self.hint.configure(text=t("콘솔에는 18글자쯤만 보여서 뒤쪽이 잘립니다.", "The console shows about 18 letters, so the end will be cut off.") if cut else
                            t("콘솔의 DAW 목록에 이 컴퓨터가 이 이름으로 표시됩니다.", "This is how the console's DAW list names this computer."),
                            fg=COLORS["warn"] if cut else SECOND)

    def progress(self, title):
        self.clear()
        self.head(title)
        self.details.clear()
        self.left, self.notes = [], []
        self.error = None

    def install(self):
        self.removing = False
        try:
            self.chosen = self.name_var.get()                  # the home screen's field (empty: the default)
        except Exception:
            pass
        self.begin()

    def ask_remove(self):
        from tkinter import messagebox
        if messagebox.askokcancel(t("SoySauce Link를 제거할까요?", "Remove SoySauce Link?"),
                                  t("프로그램, 로그인 항목, 설정, 로그, Studio Pro의 CS18AI 장치와 노브 매핑을 모두 지웁니다. 먼저 Studio Pro를 종료해 주세요.",
                                    "This removes the program, login item, settings and logs, and Studio Pro's CS18AI device and knob mapping. Quit Studio Pro first."),
                                  parent=self.root):
            self.removing = True
            self.begin()

    def begin(self):
        self.progress(t("확인하는 중", "Checking") if self.removing else t("이 컴퓨터를 확인하는 중", "Checking this PC"))
        self.checked_ids = []
        self.run(["check"], self.after_check)

    def after_check(self, code):
        if code != 0:
            if self.error:
                return self.finished(1)
            return self.failed_checks()
        self.progress(t("제거하는 중", "Removing") if self.removing else t("설치하는 중", "Installing"))
        self.run(["uninstall", "--yes"] if self.removing else ["install", "--yes", "--name", getattr(self, "chosen", "")], self.finished)

    def failed_checks(self):
        self.head(t("아직 준비되지 않았습니다", "Not ready yet"), t("표시된 항목을 해결한 뒤 다시 확인하세요.", "Fix what is marked, then check again."))
        specs = [(t("다시 확인", "Check again"), self.install, True), (t("취소", "Cancel"), self.home, False)]
        if any("loopMIDI" in d and '"state": "bad"' in d for d in self.details):
            specs.insert(0, (t("loopMIDI 준비", "Set up loopMIDI"), self.setup_loopmidi, False))
        self.buttons(*specs)

    def setup_loopmidi(self):
        self.progress(t("loopMIDI를 준비하는 중", "Getting loopMIDI ready"))
        self.run(["loopmidi"], lambda code: self.after_loopmidi(code))

    def after_loopmidi(self, code):
        self.head(t("loopMIDI를 열었습니다", "loopMIDI is open"),
                  t("loopMIDI 창에서 포트 이름을 하나씩 입력하고 + 버튼을 누른 뒤, 다시 확인하세요.", "In the loopMIDI window type each port name, press the + button, then check again."))
        self.buttons((t("다시 확인", "Check again"), self.install, True), (t("취소", "Cancel"), self.home, False))

    def finished(self, code):
        if code == 0:
            what = t("제거했습니다", "Removed") if self.removing else t("설치했습니다", "Installed")
            self.head(what, (t("남은 일이 있습니다.", "A few things are left for you.") if self.left else t("모두 끝났습니다.", "Everything is done.")))
            for w in self.body.winfo_children():             # the steps are history now: keep what needs a look and what is left
                w.destroy()
            for note in self.notes:
                self.line("warn", note)
            if self.left:
                self.heading(t("남은 일", "What is left for you"))
                for i, item in enumerate(self.left, 1):
                    self.number(i, item)
            self.buttons((t("완료", "Done"), self.root.destroy, True))
        else:
            self.head(t("문제가 생겼습니다", "Something went wrong"), self.error or "")
            for w in self.body.winfo_children():             # the steps are history: say which one failed
                w.destroy()
            if self.last_step:
                self.line("bad", t("멈춘 단계: ", "Stopped at: ") + self.last_step)
            self.text(self.body, t("'자세히 복사'를 눌러 내용을 보내 주시면 원인을 찾을 수 있습니다.", "Press Copy details and send it along to find the cause."),
                      12, color=SECOND).pack(fill="x", pady=(self.s(10), 0))
            self.buttons((t("닫기", "Close"), self.home, True), (t("자세히 복사", "Copy details"), self.copy_details, False))

    def copy_details(self):
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(self.details))


# ---------------------------------------------------------------- pictures of every screen
def snapshots(window, folder):
    os.makedirs(folder, exist_ok=True)

    def settle():
        for _ in range(8):
            window.root.update()
        window.tick()
        window.root.update()

    def save(name):
        settle()
        r = window.root
        box = (r.winfo_rootx(), r.winfo_rooty(), r.winfo_rootx() + r.winfo_width(), r.winfo_rooty() + r.winfo_height())
        path = os.path.join(folder, name + ".png")
        try:
            if sys.platform == "darwin":                      # trying the layout on a Mac
                import subprocess
                subprocess.run(["screencapture", "-x", "-R", "%d,%d,%d,%d" % (box[0], box[1], box[2] - box[0], box[3] - box[1]), path])
            else:
                from PIL import ImageGrab
                ImageGrab.grab(bbox=box).save(path)
        except Exception as e:
            print("snapshot failed:", repr(e))

    def feed(events):
        for e in events:
            window.handle(e)

    window.root.attributes("-topmost", True)
    window.home()
    save("1-home")
    window.progress(t("이 컴퓨터를 확인하는 중", "Checking this PC"))
    feed([{"t": "section", "text": t("이 컴퓨터 확인", "Checking this PC")},
          {"t": "line", "state": "ok", "text": t("Studio Pro가 종료되어 있음", "Studio Pro is closed")},
          {"t": "line", "state": "bad", "text": t("loopMIDI 포트가 없음", "loopMIDI ports missing")},
          {"t": "info", "text": t('loopMIDI에서 이 이름 그대로 포트를 두 개 만드세요: "CS18AI to DAW", "CS18AI from DAW"', 'In loopMIDI create two ports with exactly these names: "CS18AI to DAW", "CS18AI from DAW"')},
          {"t": "info", "text": "tobias-erichsen.de/software/loopmidi.html"}])
    window.details.append('"loopMIDI" "state": "bad"')
    window.failed_checks()
    save("2-check-failed")
    window.progress(t("설치하는 중", "Installing"))
    feed([{"t": "section", "text": t("설치", "Installing")},
          {"t": "step", "i": 1, "n": 4, "label": t("장치 파일", "Device files")}, {"t": "done", "state": "ok", "text": t("4개 복사", "4 copied")},
          {"t": "step", "i": 2, "n": 4, "label": t("노브 매핑", "Knob mapping")}, {"t": "done", "state": "warn", "text": t("콘솔의 노브 배치 데이터를 못 찾음", "console knob layout not found")},
          {"t": "step", "i": 3, "n": 4, "label": t("Studio Pro 장치", "Studio Pro device")}, {"t": "done", "state": "skip", "text": t("직접 추가 (아래 안내)", "add by hand (see below)")},
          {"t": "step", "i": 4, "n": 4, "label": t("로그인 시 시작", "Start at login")}])
    save("3-running")
    window.finish_step(t("실행 중", "running"), "ok")
    window.left = [t("방화벽 창이 뜨면 개인 네트워크를 허용하세요.", "If a firewall window appears, allow private networks."),
                   t("Studio Pro > 환경설정 > 외부 장치에서 'PreSonus > CS18AI'를 추가하세요.\n받기 포트 'CS18AI to DAW', 보내기 포트 'CS18AI from DAW'",
                     "In Studio Pro: Preferences > External Devices, add 'PreSonus > CS18AI'.\nReceive port 'CS18AI to DAW', send port 'CS18AI from DAW'"),
                   t("콘솔의 DAW 목록에서 'SoySauce Windows' 항목을 고르세요.", "In the console's DAW list, choose 'SoySauce Windows'."),
                   t("loopMIDI가 로그인할 때 자동으로 켜지도록 설정하세요.", "Set loopMIDI to start when you log in.")]
    window.finished(0)
    save("4-done")
    window.progress(t("설치하는 중", "Installing"))
    window.error = t("Studio Pro가 켜져 있습니다. 완전히 종료한 뒤 다시 실행하세요.", "Studio Pro is running. Quit it completely and run this again.")
    window.finished(1)
    save("5-error")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)       # before the window: sharp text on high-DPI screens
        except Exception:
            pass
    import tkinter
    window = Window(tkinter)
    if "--snapshot" in argv:
        snapshots(window, argv[argv.index("--snapshot") + 1])
        window.root.destroy()
        return 0
    window.home()
    window.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
