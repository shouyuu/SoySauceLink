"""The information window of the Windows program (tkinter): the counterpart of the About window of the macOS menu bar
app (mcu/app.m). The tray icon's menu opens it by starting SoySauceLink-Setup.exe --about.

    SoySauceLink-Setup.exe --about                   the window
    SoySauceLink-Setup.exe --about --snapshot DIR    saves both pages as PNG files
"""
import os
import sys
import webbrowser

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import consolename  # noqa: E402
import ui  # noqa: E402

VERSION = "1.0.2"
W, H = 420, 568
BG, INK, SECOND, TERTIARY = "#ffffff", "#1b1b1b", "#6a6a6a", "#9a9a9a"
ACCENT, PILL = "#ff4d4d", "#f0f0f0"
PORTFOLIO, X = "https://page.jellyfish.moe/portfolio/", "https://x.com/SoySauceStudio"
t = ui.t


def keys():
    return [("Mix 1–8", t("센드 믹스", "Send mixes")),
            (t("뮤트 그룹 1–4", "Mute groups 1–4"), t("선택 트랙 오토메이션", "Automation, selected track")),
            (t("뮤트 그룹 5–7", "Mute groups 5–7"), t("전체 트랙 오토메이션", "Automation, every track")),
            ("Option + Select", t("녹음 대기", "Record arm")),
            ("Assign Edit", t("Flex 페이더에 지정", "Track to the Flex fader")),
            ("FX Edit", t("인서트 · 센드 · 플러그인 노브", "Inserts · sends · plug-in knobs"))]


class About:
    def __init__(self, tk):
        self.tk = tk
        self.root = tk.Tk()
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        s = self.s
        self.root.title(t("SoySauce Link 정보", "About SoySauce Link"))
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        x, y = (self.root.winfo_screenwidth() - s(W)) // 2, (self.root.winfo_screenheight() - s(H)) // 3
        self.root.geometry("%dx%d+%d+%d" % (s(W), s(H), x, y))
        family = "Malgun Gothic" if ui.KO else "Segoe UI"
        if sys.platform != "win32":
            family = "Helvetica"
        self.f = lambda size, bold=False: (family, -s(size), "bold" if bold else "normal")
        try:
            icon = self.here("icon-144.png" if self.scale >= 1.4 else "icon-72.png")
            self.icon = tk.PhotoImage(file=icon) if icon else None
        except Exception:
            self.icon = None
        try:
            ico = self.here("app.ico")
            if ico and sys.platform == "win32":
                self.root.iconbitmap(ico)
        except Exception:
            pass

        tk.Label(self.root, image=self.icon, bg=BG).pack(pady=(s(30), 0))
        tk.Label(self.root, text="SoySauce Link", font=self.f(26, True), bg=BG, fg=INK).pack(pady=(s(10), 0))
        tk.Label(self.root, text="for StudioLive CS18AI  ·  %s" % VERSION, font=self.f(12), bg=BG, fg=SECOND).pack(pady=(s(2), 0))
        self.tabs = tk.Frame(self.root, bg=BG)
        self.tabs.pack(pady=(s(16), 0))
        self.tab_buttons = []
        for i, name in enumerate((t("시작하기", "Set up"), t("콘솔 조작", "Console keys"))):
            b = tk.Label(self.tabs, text=name, font=self.f(13, True), width=11, pady=s(5), cursor="hand2")
            b.pack(side="left", padx=(0 if i == 0 else s(2), 0))
            b.bind("<Button-1>", lambda e, n=i: self.show(n))
            self.tab_buttons.append(b)
        self.pages = tk.Frame(self.root, bg=BG)
        self.pages.pack(fill="x", padx=s(24), pady=(s(22), 0))
        self.page = [self.start_page(), self.keys_page()]

        row = tk.Frame(self.root, bg=BG)
        row.pack(pady=(s(26), 0))
        for label, link in (("Chester Park", PORTFOLIO), ("X(Twitter)", X)):
            b = tk.Label(row, text=label, font=self.f(12, True), bg=PILL, fg=INK, width=13, pady=s(5), cursor="hand2")
            b.pack(side="left", padx=s(5))
            b.bind("<Button-1>", lambda e, u=link: webbrowser.open(u))
        tk.Label(self.root, text=t("비공식 프로젝트이며 PreSonus, Fender와 관련이 없습니다.\nStudioLive, Studio Pro는 각 소유자의 상표입니다.",
                                   "Unofficial. Not affiliated with PreSonus or Fender.\nStudioLive and Studio Pro are trademarks of their owners."),
                 font=self.f(10), bg=BG, fg=TERTIARY, justify="center").pack(side="bottom", pady=(0, s(16)))
        self.show(0)

    def s(self, v):
        return int(round(v * self.scale))

    def here(self, name):
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
        for p in (os.path.join(base, name), os.path.join(base, "app-assets", name), os.path.join(base, "mcu", "app-assets", name)):
            if os.path.exists(p):
                return p
        return None

    def label(self, parent, text, size, bold=False, color=INK, **kw):
        return self.tk.Label(parent, text=text, font=self.f(size, bold), bg=BG, fg=color, wraplength=self.s(W - 60), justify="center", **kw)

    def start_page(self):
        p = self.tk.Frame(self.pages, bg=BG)
        name = consolename.get()
        self.label(p, t("콘솔에서 “%s” 항목을 선택하세요" % name, "Pick “%s” on the console" % name), 15, True).pack()
        self.label(p, t("DAW 목록에 표시됩니다. 연결되지 않으면 다시 선택해 주세요.", "It is in the DAW list. Pick it again if it drops."), 12, color=SECOND).pack(pady=(self.s(3), 0))
        self.label(p, t("Studio Pro에 CS18AI를 추가하세요", "Add CS18AI to Studio Pro"), 15, True).pack(pady=(self.s(26), 0))
        self.label(p, t("외부 장치 → PreSonus → CS18AI, 받기·보내기 포트는 CS18AI to DAW / CS18AI from DAW",
                        "External Devices → PreSonus → CS18AI, ports CS18AI to DAW / CS18AI from DAW"), 12, color=SECOND).pack(pady=(self.s(3), 0))
        legend = self.tk.Frame(p, bg=BG)
        legend.pack(pady=(self.s(28), 0))
        for color, text in (("#f0aa28", t("대기", "Waiting")), ("#2ecc71", t("작동", "Working"))):
            cell = self.tk.Frame(legend, bg=BG)
            cell.pack(side="left", padx=self.s(30))
            n = self.s(24)
            c = self.tk.Canvas(cell, width=n, height=n, bg=BG, highlightthickness=0)
            c.create_oval(2, 2, n - 2, n - 2, fill=color, outline="")
            c.pack()
            self.label(cell, text, 11, color=SECOND).pack(pady=(self.s(4), 0))
        self.label(p, t("작업 표시줄 알림 영역의 아이콘 점 색입니다", "The dot on the tray icon"), 11, color=TERTIARY).pack(pady=(self.s(10), 0))
        return p

    def keys_page(self):
        p = self.tk.Frame(self.pages, bg=BG)
        grid = self.tk.Frame(p, bg=BG)
        grid.pack()
        for i, (name, what) in enumerate(keys()):
            self.tk.Label(grid, text=name, font=self.f(12, True), bg=BG, fg=INK, anchor="e", width=18).grid(row=i, column=0, sticky="e", pady=self.s(5))
            self.tk.Label(grid, text=what, font=self.f(12), bg=BG, fg=SECOND, anchor="w").grid(row=i, column=1, sticky="w", padx=(self.s(14), 0))
        return p

    def show(self, n):
        for i, (page, b) in enumerate(zip(self.page, self.tab_buttons)):
            page.pack_forget()
            b.configure(bg=ACCENT if i == n else PILL, fg="#ffffff" if i == n else INK)
        self.page[n].pack()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    import tkinter
    window = About(tkinter)
    if "--snapshot" in argv:
        folder = argv[argv.index("--snapshot") + 1]
        os.makedirs(folder, exist_ok=True)
        window.root.attributes("-topmost", True)
        for n, name in enumerate(("about-start", "about-keys")):
            window.show(n)
            for _ in range(10):
                window.root.update()
            r = window.root
            box = (r.winfo_rootx(), r.winfo_rooty(), r.winfo_rootx() + r.winfo_width(), r.winfo_rooty() + r.winfo_height())
            try:
                from PIL import ImageGrab
                ImageGrab.grab(bbox=box).save(os.path.join(folder, name + ".png"))
            except Exception as e:
                print("snapshot failed:", repr(e))
        window.root.destroy()
        return 0
    window.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
