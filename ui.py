"""화면 부품 — 둥근 버튼·아이콘·말풍선 도움말·팝오버. 그림은 모두 코드로 그림 (외부 그림 파일 없음)"""
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

BG = "#16181d"          # 가장 뒤
PANEL = "#1f2228"       # 패널
PANEL2 = "#2a2e36"      # 버튼·입력칸
HOVER = "#363b45"
LINE = "#343943"
TEXT = "#eceef1"
SUB = "#98a0ab"
DIM = "#5d646f"
ACCENT = "#22d3b0"
ACCENT_H = "#4be3c6"
ACCENT_D = "#17a88c"
SELROW = "#1d4a45"
INK = "#06231d"

FONT = ("맑은 고딕", 10)
FONT_B = ("맑은 고딕", 10, "bold")
FONT_S = ("맑은 고딕", 9)

_keep = {}              # Tk 가 그림을 놓치지 않게 붙잡아 둠
_root = None
SC = 1.0                # 화면 배율 (100% = 1.0)


def init(root):
    global _root, SC
    _root = root
    _keep.clear()
    SC = max(1.0, float(root.tk.call("tk", "scaling")) / 1.3333)


def px(v):
    return int(round(v * SC))


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ── 아이콘 (24칸 기준) ──
def _draw_icon(d, n, c, k):
    def L(*p, w=2.0):
        q = [v * k for v in p]
        d.line(q, fill=c, width=int(w * k), joint="curve")
        r = w * k / 2
        for i in (0, len(q) - 2):
            d.ellipse([q[i] - r, q[i + 1] - r, q[i] + r, q[i + 1] + r], fill=c)

    def P(*p):
        d.polygon([v * k for v in p], fill=c)

    def R(a, b, e, f, r=1.5, w=None):
        box = [a * k, b * k, e * k, f * k]
        d.rounded_rectangle(box, r * k, fill=None if w else c, outline=c if w else None, width=int((w or 0) * k))

    def O(x, y, r, w=None):
        box = [(x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k]
        d.ellipse(box, fill=None if w else c, outline=c if w else None, width=int((w or 0) * k))
    if n == "play":
        P(8, 5, 19, 12, 8, 19)
    elif n == "pause":
        R(7, 5, 10.5, 19), R(13.5, 5, 17, 19)
    elif n == "prev":
        R(5, 6, 7, 18, 1), P(18, 6, 9, 12, 18, 18)
    elif n == "next":
        R(17, 6, 19, 18, 1), P(6, 6, 15, 12, 6, 18)
    elif n == "back":
        L(14.5, 6, 8.5, 12, 14.5, 18, w=2.2)
    elif n == "fwd":
        L(9.5, 6, 15.5, 12, 9.5, 18, w=2.2)
    elif n == "cut":
        O(7, 6.5, 2.7, 1.8), O(7, 17.5, 2.7, 1.8), L(9.3, 8.2, 19.5, 17), L(9.3, 15.8, 19.5, 7)
    elif n == "keep":
        L(5, 12.5, 10, 17.5, 19.5, 7, w=2.4)
    elif n == "trash":
        L(5, 7, 19, 7), L(9.5, 7, 9.5, 4.5, 14.5, 4.5, 14.5, 7), L(7, 7, 8, 19.5, 16, 19.5, 17, 7)
        L(10.5, 10.5, 10.8, 16, w=1.5), L(13.5, 10.5, 13.2, 16, w=1.5)
    elif n == "in":
        L(9, 4.5, 5.5, 4.5, 5.5, 19.5, 9, 19.5), L(19, 12, 10, 12), L(13, 8.7, 9.7, 12, 13, 15.3)
    elif n == "out":
        L(15, 4.5, 18.5, 4.5, 18.5, 19.5, 15, 19.5), L(5, 12, 14, 12), L(11, 8.7, 14.3, 12, 11, 15.3)
    elif n == "plus":
        L(12, 5, 12, 19, w=2.2), L(5, 12, 19, 12, w=2.2)
    elif n == "minus":
        L(5, 12, 19, 12, w=2.2)
    elif n == "crop":
        L(7, 3, 7, 17, 21, 17), L(3, 7, 17, 7, 17, 21)
    elif n == "split":
        L(12, 4, 12, 20, w=1.8), L(8, 7, 4.5, 7, 4.5, 17, 8, 17), L(16, 7, 19.5, 7, 19.5, 17, 16, 17)
    elif n == "undo":
        L(8.5, 5, 4.5, 9, 8.5, 13), L(5, 9, 14, 9, 17.5, 10.3, 19, 13.7, 17.5, 17, 14, 18.5, 9, 18.5)
    elif n == "redo":
        L(15.5, 5, 19.5, 9, 15.5, 13), L(19, 9, 10, 9, 6.5, 10.3, 5, 13.7, 6.5, 17, 10, 18.5, 15, 18.5)
    elif n == "fit":
        L(4.5, 5, 4.5, 19), L(19.5, 5, 19.5, 19), L(7.5, 12, 16.5, 12), L(10, 9.3, 7.3, 12, 10, 14.7)
        L(14, 9.3, 16.7, 12, 14, 14.7)
    elif n in ("sound", "mute"):
        P(4, 9.3, 7.5, 9.3, 12, 5.3, 12, 18.7, 7.5, 14.7, 4, 14.7)
        if n == "sound":
            d.arc([9.5 * k, 8 * k, 16.5 * k, 16 * k], -55, 55, fill=c, width=int(1.8 * k))
            d.arc([9 * k, 5 * k, 20.5 * k, 19 * k], -52, 52, fill=c, width=int(1.8 * k))
        else:
            L(15, 9.5, 20, 14.5), L(20, 9.5, 15, 14.5)
    elif n == "sliders":
        for y, x in ((6.5, 15), (12, 9), (17.5, 14)):
            L(4.5, y, 19.5, y, w=1.7), O(x, y, 2.5)
    elif n == "palette":
        O(8, 8, 3.6), O(16, 8, 3.6, 1.8), O(8, 16, 3.6, 1.8), O(16, 16, 3.6)
    elif n == "export":
        L(12, 15, 12, 4.5, w=2.2), L(7.5, 8.7, 12, 4.3, 16.5, 8.7, w=2.2), L(4.5, 14.5, 4.5, 19.5, 19.5, 19.5, 19.5, 14.5, w=2.2)
    elif n == "menu":
        for y in (6.5, 12, 17.5):
            L(5, y, 19, y)
    elif n == "folder":
        L(4, 18.5, 4, 5.5, 9.5, 5.5, 11.5, 8, 20, 8, 20, 18.5, 4, 18.5)
    elif n == "refresh":
        d.arc([5 * k, 5 * k, 19 * k, 19 * k], 20, 310, fill=c, width=int(2 * k)), P(14.5, 8.8, 20.3, 9.3, 18.6, 3.6)
    elif n == "film":
        R(3.5, 5.5, 20.5, 18.5, 2, 1.8)
        for x in (7, 12, 17):
            R(x - .9, 7.8, x + .9, 9.4, .4), R(x - .9, 14.6, x + .9, 16.2, .4)
    elif n == "wrench":
        L(5.5, 18.5, 13, 11, w=3.2), O(15.5, 8.5, 4.6, 2.6)
    elif n == "x":
        L(7, 7, 17, 17), L(17, 7, 7, 17)
    elif n == "draw":
        for a in (4, 10.5, 17):
            L(a, 5, a + 3, 5, w=1.8), L(a, 19, a + 3, 19, w=1.8)
        for b in (9, 14.5):
            L(4, b - 1, 4, b + 1.5, w=1.8), L(20, b - 1, 20, b + 1.5, w=1.8)
        O(12, 12, 2.2)
    elif n == "whole":
        R(3.5, 6, 20.5, 18, 2, 1.9), L(7.5, 12, 16.5, 12, w=1.8), L(9.7, 9.8, 7.5, 12, 9.7, 14.2, w=1.8)
        L(14.3, 9.8, 16.5, 12, 14.3, 14.2, w=1.8)
    elif n == "power":
        d.arc([5 * k, 6 * k, 19 * k, 20 * k], -55, 235, fill=c, width=int(2 * k)), L(12, 4, 12, 12)


def icon(name, color=TEXT, size=18):
    key = (name, color, size, "i")
    if key not in _keep:
        s = px(size)
        k = s * 4 / 24
        im = Image.new("RGBA", (s * 4, s * 4), rgb(color) + (0,))
        _draw_icon(ImageDraw.Draw(im), name, rgb(color) + (255,), k)
        _keep[key] = ImageTk.PhotoImage(im.resize((s, s), Image.LANCZOS), master=_root)
    return _keep[key]


def chip(color, w=12, h=12, r=3, dash=False):
    """색 표시용 작은 네모"""
    key = ("chip", color, w, h, dash)
    if key not in _keep:
        W, H = px(w), px(h)
        im = Image.new("RGBA", (W * 4, H * 4), rgb(color) + (0,))
        d = ImageDraw.Draw(im)
        if dash:
            d.rounded_rectangle([2, 2, W * 4 - 3, H * 4 - 3], px(r) * 4, outline=rgb(color) + (255,), width=max(5, px(2) * 3))
        else:
            d.rounded_rectangle([0, 0, W * 4 - 1, H * 4 - 1], px(r) * 4, fill=rgb(color) + (255,))
        _keep[key] = ImageTk.PhotoImage(im.resize((W, H), Image.LANCZOS), master=_root)
    return _keep[key]


def _round(fill, r=7, line=None, size=None, wide=(320, 72)):
    """모서리만 둥근 네모 (버튼 바탕). ttk 는 가운데를 타일처럼 반복해 그리므로, 가운데가 작으면 버튼 하나에
    수백 번을 그려 화면 전체가 느려짐 → 가운데를 버튼보다 크게 만들어 한 번에 그리게 함"""
    key = ("round", fill, r, line, size, wide)
    if key not in _keep:
        R = px(r)
        s = size or (R * 2 + 4)
        im = Image.new("RGBA", (s * 4, s * 4), rgb(line or fill or PANEL) + (0,))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, s * 4 - 1, s * 4 - 1], R * 4, fill=rgb(fill) + (255,) if fill else None,
                            outline=rgb(line) + (255,) if line else None, width=4 if line else 0)
        im = im.resize((s, s), Image.LANCZOS)
        W, H = max(s, px(wide[0])), max(s, px(wide[1]))
        k = s // 2
        big = im.resize((W, H), Image.NEAREST, box=(k, k, k + 1, k + 1))
        for x0, x1, X0, X1 in ((0, k, 0, k), (k, k + 1, k, W - k), (s - k, s, W - k, W)):
            for y0, y1, Y0, Y1 in ((0, k, 0, k), (k, k + 1, k, H - k), (s - k, s, H - k, H)):
                if X1 > X0 and Y1 > Y0:
                    big.paste(im.resize((X1 - X0, Y1 - Y0), Image.NEAREST, box=(x0, y0, x1, y1)), (X0, Y0))
        _keep[key] = ImageTk.PhotoImage(big, master=_root)
    return _keep[key]


def _check(on, dis=False):
    key = ("check", on, dis)
    if key not in _keep:
        s, g = px(17), px(7)
        im = Image.new("RGBA", ((s + g) * 4, s * 4), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        k = s * 4 / 24
        box = [1.5 * k, 1.5 * k, 22.5 * k, 22.5 * k]
        if on:
            d.rounded_rectangle(box, 5.5 * k, fill=rgb(DIM if dis else ACCENT) + (255,))
            _draw_icon(d, "keep", rgb(INK) + (255,), k)
        else:
            d.rounded_rectangle(box, 5.5 * k, fill=rgb(PANEL2) + (255,), outline=rgb(DIM) + (255,), width=int(2 * k))
        _keep[key] = ImageTk.PhotoImage(im.resize((s + g, s), Image.LANCZOS), master=_root)
    return _keep[key]


def _radio(on):
    key = ("radio", on)
    if key not in _keep:
        s, g = px(17), px(7)
        im = Image.new("RGBA", ((s + g) * 4, s * 4), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        k = s * 4 / 24
        d.ellipse([2 * k, 2 * k, 22 * k, 22 * k], fill=rgb(PANEL2) + (255,), outline=rgb(ACCENT if on else DIM) + (255,),
                  width=int(2.2 * k))
        if on:
            d.ellipse([7 * k, 7 * k, 17 * k, 17 * k], fill=rgb(ACCENT) + (255,))
        _keep[key] = ImageTk.PhotoImage(im.resize((s + g, s), Image.LANCZOS), master=_root)
    return _keep[key]


def _button_style(st, name, bg, normal, hover, press, fg, disabled=None, pad=(10, 5), r=7, font=FONT, on=None, line=None,
                  on_fg=None, dis_fg=DIM):
    """둥근 버튼 모양 하나. on: 켜진 상태(라디오·탭) 색"""
    el = name.replace(".", "_") + "_bg"
    states = [("disabled", _round(disabled or normal, r))]
    if on:
        states.append(("selected", _round(on, r)))
    states += [("pressed", _round(press, r)), ("active", _round(hover, r, line))]
    st.element_create(el, "image", _round(normal, r, line), *states, border=px(r) + 1, padding=0,
                      sticky="nsew", width=px(r) * 2 + 2, height=px(r) * 2 + 2)
    st.layout(name, [(el, {"sticky": "nsew", "children": [("Button.padding", {"sticky": "nsew", "children": [
        ("Button.label", {"sticky": "nsew"})]})]})])
    st.configure(name, background=bg, foreground=fg, font=font, padding=tuple(px(p) for p in pad), borderwidth=0,
                 anchor="center", relief="flat", width=0)
    st.map(name, background=[], foreground=[("disabled", dis_fg)] + ([("selected", on_fg or fg)] if on else []),
           relief=[])


def theme(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    root.configure(bg=BG)
    root.option_add("*Font", FONT)
    for k, v in (("background", PANEL2), ("foreground", TEXT), ("selectBackground", ACCENT_D),
                 ("selectForeground", "white"), ("borderWidth", 0), ("highlightThickness", 0)):
        root.option_add("*TCombobox*Listbox." + k, v)
    st.configure(".", background=PANEL, foreground=TEXT, fieldbackground=PANEL2, bordercolor=LINE, lightcolor=PANEL2,
                 darkcolor=PANEL2, troughcolor=BG, focuscolor=ACCENT, selectbackground=ACCENT_D,
                 selectforeground="white", insertcolor=TEXT, font=FONT, arrowcolor=SUB)
    st.configure("TFrame", background=BG)
    st.configure("Panel.TFrame", background=PANEL)
    st.configure("Card.TFrame", background=PANEL2)
    for n, bg, fg, f in (("TLabel", BG, TEXT, FONT), ("Panel.TLabel", PANEL, TEXT, FONT), ("Sub.TLabel", PANEL, SUB, FONT_S),
                         ("SubBG.TLabel", BG, SUB, FONT_S), ("Head.TLabel", PANEL, TEXT, ("맑은 고딕", 11, "bold")),
                         ("Name.TLabel", PANEL, TEXT, FONT_B),
                         ("Time.TLabel", PANEL, ACCENT, ("Consolas", 13, "bold")),
                         ("TimeSub.TLabel", PANEL, SUB, ("Consolas", 11))):
        st.configure(n, background=bg, foreground=fg, font=f)
    # 버튼
    _button_style(st, "TButton", PANEL, PANEL2, HOVER, LINE, TEXT, disabled=PANEL2, pad=(12, 5))
    _button_style(st, "Tool.TButton", PANEL, PANEL2, HOVER, LINE, TEXT, disabled=PANEL2, pad=(9, 4))
    _button_style(st, "Flat.TButton", PANEL, PANEL, HOVER, PANEL2, TEXT, pad=(7, 5), font=FONT_S)
    _button_style(st, "Icon.TButton", PANEL, PANEL, HOVER, PANEL2, TEXT, pad=(6, 6))
    _button_style(st, "Play.TButton", PANEL, PANEL2, HOVER, LINE, TEXT, pad=(9, 9), r=19)
    _button_style(st, "Accent.TButton", PANEL, ACCENT, ACCENT_H, ACCENT_D, INK, disabled="#24524a", pad=(16, 6), r=9,
                  font=FONT_B, dis_fg="#7fa39b")
    _button_style(st, "On.TButton", PANEL, SELROW, "#245c55", "#1a413d", ACCENT, pad=(7, 5), font=FONT_S)
    _button_style(st, "Warn.TButton", PANEL, "#5a2a30", "#713640", "#4b2328", "#ffc9ce", pad=(10, 4), font=FONT_S)
    _button_style(st, "Tab.TButton", PANEL, PANEL, PANEL2, PANEL2, SUB, pad=(14, 6), font=FONT_B)
    _button_style(st, "TabOn.TButton", PANEL, PANEL2, PANEL2, PANEL2, ACCENT, pad=(14, 6), font=FONT_B)
    _button_style(st, "QTab.TButton", PANEL, PANEL, PANEL2, PANEL2, SUB, pad=(8, 3), font=FONT_S)
    _button_style(st, "QTabOn.TButton", PANEL, PANEL2, PANEL2, PANEL2, ACCENT, pad=(8, 3), font=FONT_S)
    _button_style(st, "Seg.Toolbutton", PANEL, PANEL2, HOVER, LINE, SUB, on=ACCENT_D, on_fg="white", pad=(10, 4), r=6,
                  font=FONT_S)
    # 체크·라디오
    st.element_create("Chk.ind", "image", _check(False), ("disabled selected", _check(True, True)),
                      ("selected", _check(True)), sticky="w")
    st.element_create("Rad.ind", "image", _radio(False), ("selected", _radio(True)), sticky="w")
    for n, el in (("TCheckbutton", "Chk.ind"), ("BG.TCheckbutton", "Chk.ind"), ("TRadiobutton", "Rad.ind")):
        kind = "Checkbutton" if "Check" in n else "Radiobutton"
        st.layout(n, [(kind + ".padding", {"sticky": "nsew", "children": [
            (el, {"side": "left", "sticky": ""}), (kind + ".label", {"side": "left", "sticky": "nsew"})]})])
        st.configure(n, background=BG if n.startswith("BG") else PANEL, foreground=TEXT, padding=(px(2), px(3)))
        st.map(n, background=[], foreground=[("disabled", DIM)])
    # 입력칸
    st.element_create("Field.bg", "image", _round(PANEL2, 6, LINE), ("focus", _round(PANEL2, 6, ACCENT_D)),
                      border=px(6) + 1, padding=0, sticky="nsew", width=px(6) * 2 + 2, height=px(6) * 2 + 2)
    st.layout("TEntry", [("Field.bg", {"sticky": "nsew", "children": [("Entry.padding", {"sticky": "nsew", "children": [
        ("Entry.textarea", {"sticky": "nsew"})]})]})])
    st.configure("TEntry", foreground=TEXT, fieldbackground=PANEL2, padding=(px(7), px(4)))
    st.layout("TCombobox", [("Field.bg", {"sticky": "nsew", "children": [
        ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])
    st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=TEXT, arrowcolor=SUB, borderwidth=0,
                 bordercolor=PANEL2, padding=(px(7), px(4)), arrowsize=px(14))
    st.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", TEXT)],
           background=[("active", PANEL2)], selectbackground=[("readonly", PANEL2)],
           selectforeground=[("readonly", TEXT)])
    st.configure("TSpinbox", fieldbackground=PANEL2, foreground=TEXT, background=PANEL2, arrowcolor=SUB,
                 bordercolor=LINE, padding=(px(6), px(3)), arrowsize=px(12))
    # 목록
    st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=px(28), borderwidth=0,
                 bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
    st.layout("Treeview", [("Treeview.treearea", {"sticky": "nsew"})])
    st.map("Treeview", background=[("selected", SELROW)], foreground=[("selected", "white")])
    st.configure("Treeview.Heading", background=PANEL, foreground=SUB, font=FONT_S, relief="flat", borderwidth=0,
                 bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL, padding=(px(4), px(3)))
    st.map("Treeview.Heading", background=[("active", PANEL)])
    # 얇은 스크롤바
    for o in ("Vertical", "Horizontal"):
        el = o + "Thumb.img"
        w = px(9)
        big = (9, 700) if o == "Vertical" else (1200, 9)
        st.element_create(el, "image", _round("#444b57", 4, size=w, wide=big), ("pressed", _round(SUB, 4, size=w, wide=big)),
                          ("active", _round("#5a6270", 4, size=w, wide=big)), border=px(4), sticky="nsew",
                          width=w, height=w)
        st.layout(o + ".TScrollbar", [(o + ".Scrollbar.trough", {"sticky": "ns" if o == "Vertical" else "ew", "children": [
            (el, {"expand": "1", "sticky": "nsew"})]})])
        st.configure(o + ".TScrollbar", troughcolor=PANEL, background=PANEL, bordercolor=PANEL, lightcolor=PANEL,
                     darkcolor=PANEL, borderwidth=0, relief="flat", troughrelief="flat")
    st.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL2, bordercolor=PANEL2, lightcolor=ACCENT,
                 darkcolor=ACCENT, thickness=px(6), borderwidth=0)
    st.configure("TLabelframe", background=PANEL, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE)
    st.configure("TLabelframe.Label", background=PANEL, foreground=SUB, font=FONT_S)
    st.configure("TPanedwindow", background=BG)
    st.configure("Sash", sashthickness=px(7), gripcount=0, background=BG, bordercolor=BG, lightcolor=BG, darkcolor=BG)
    st.configure("TSeparator", background=LINE)


class Tip:
    """버튼 위에 잠깐 머물면 뜨는 설명 (단축키 포함)"""
    def __init__(self, w, text):
        self.w, self.text, self.win, self.job = w, text, None, None
        w.bind("<Enter>", self._enter, add="+")
        w.bind("<Leave>", self._hide, add="+")
        w.bind("<ButtonPress>", self._hide, add="+")
        w.bind("<Destroy>", self._hide, add="+")

    def _enter(self, _e):
        self._hide()
        self.job = self.w.after(450, self._show)

    def _show(self):
        self.job = None
        if not self.w.winfo_ismapped():
            return
        t = self.win = tk.Toplevel(self.w)
        t.overrideredirect(True)
        try:
            t.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(t, text=self.text, bg="#0d0f12", fg=TEXT, font=FONT_S, padx=px(9), pady=px(5), justify="left",
                 highlightbackground=LINE, highlightthickness=1).pack()
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        x = self.w.winfo_rootx() + self.w.winfo_width() // 2 - w // 2
        y = self.w.winfo_rooty() + self.w.winfo_height() + px(6)
        x = max(4, min(x, t.winfo_screenwidth() - w - 4))
        if y + h > t.winfo_screenheight() - 40:
            y = self.w.winfo_rooty() - h - px(6)
        t.geometry(f"+{x}+{y}")

    def _hide(self, _e=None):
        try:
            if self.job:
                self.w.after_cancel(self.job)
            if self.win:
                self.win.destroy()
        except tk.TclError:
            pass
        self.job = self.win = None


def button(parent, cmd, text="", ic=None, tip=None, style="Tool.TButton", color=None, size=18, **kw):
    if ic:
        kw["image"] = icon(ic, color or (INK if style.startswith("Accent") else TEXT), size)
        kw["compound"] = "left" if text else "image"
        if text:
            text = " " + text
    b = ttk.Button(parent, text=text, command=cmd, style=style, takefocus=0, **kw)
    if tip:
        b.tip = Tip(b, tip)
    return b


def set_icon(b, ic, color=TEXT, size=18):
    b.configure(image=icon(ic, color, size))


def segmented(parent, var, values, cmd=None):
    """나란히 붙은 선택 버튼 (펼침 목록 대신)"""
    f = ttk.Frame(parent, style="Panel.TFrame")
    for v in values:
        ttk.Radiobutton(f, text=v, value=v, variable=var, style="Seg.Toolbutton", takefocus=0,
                        command=cmd or (lambda: None)).pack(side="left", padx=(0, px(3)))
    return f


class Popover:
    """버튼 옆에 뜨는 작은 창. 바깥을 누르거나 Esc 를 누르면 닫힘. 내용은 한 번 만들어 계속 씀"""
    def __init__(self, root, build):
        self.root = root
        self.win = w = tk.Toplevel(root)
        w.withdraw()
        w.overrideredirect(True)
        w.configure(bg=LINE)
        self.body = ttk.Frame(w, style="Panel.TFrame", padding=px(16))
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        build(self.body)
        self.shown = False
        self.anchor = None
        root.bind("<ButtonPress>", self._outside, add="+")
        root.bind("<Configure>", self._moved, add="+")
        root.bind("<Unmap>", lambda e: self.hide() if e.widget is root else None, add="+")
        w.bind("<Escape>", lambda e: self.hide())
        root.bind("<Escape>", lambda e: self.hide(), add="+")

    def _inside(self, w, top):
        while w is not None:
            if w is top:
                return True
            w = getattr(w, "master", None)
        return False

    def _outside(self, e):
        if self.shown and not isinstance(e.widget, str) and not self._inside(e.widget, self.win) \
                and not self._inside(e.widget, self.anchor):
            self.hide()

    def _moved(self, e):
        if self.shown and e.widget is self.root and (e.x, e.y, e.width, e.height) != self.geo:
            self.hide()

    def toggle(self, anchor, up=False):
        if self.shown:
            self.hide()
        else:
            self.show(anchor, up)

    def show(self, anchor, up=False):
        self.anchor = anchor
        w, r = self.win, self.root
        w.update_idletasks()
        W, H = w.winfo_reqwidth(), w.winfo_reqheight()
        x = anchor.winfo_rootx() + anchor.winfo_width() - W
        if x < r.winfo_rootx() + 8:
            x = anchor.winfo_rootx()
        x = max(4, min(x, w.winfo_screenwidth() - W - 4))
        y = anchor.winfo_rooty() + anchor.winfo_height() + px(6)
        if up or y + H > w.winfo_screenheight() - 40:
            y = max(4, anchor.winfo_rooty() - H - px(6))
        w.geometry(f"+{x}+{y}")
        self.geo = (r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())
        w.transient(r)
        w.deiconify()
        w.lift()
        self.shown = True
        r.after(50, self._geo)

    def _geo(self):
        r = self.root
        self.geo = (r.winfo_x(), r.winfo_y(), r.winfo_width(), r.winfo_height())

    def hide(self):
        if self.shown:
            self.shown = False
            self.win.withdraw()
            try:
                self.root.focus_force()         # 입력칸에 있던 커서를 본 창으로 (단축키가 다시 먹게)
            except tk.TclError:
                pass


def dark_menu(root):
    return tk.Menu(root, tearoff=0, bg=PANEL2, fg=TEXT, activebackground=ACCENT_D, activeforeground="white", bd=0,
                   activeborderwidth=0, relief="flat", font=FONT)


class FileList(tk.Frame):
    """영상 목록 — 작은 그림 + 파일 이름(두 줄까지 다 보이게) + 상태. ttk.Treeview 와 같은 이름의 기능만 둠"""
    STATES = {"done": "#6fd3a3", "err": "#ff8790", "busy": ACCENT, "new": "#f0c36d"}

    def __init__(self, parent, on_select, on_check, want_thumb, on_delete, on_menu):
        super().__init__(parent, bg=PANEL)
        self.on_select, self.on_check, self.want_thumb, self.on_menu = on_select, on_check, want_thumb, on_menu
        self.cv = c = tk.Canvas(self, bg=PANEL, highlightthickness=0, bd=0, takefocus=1, width=px(200))
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self._yview)
        self.sb.pack(side="right", fill="y")
        c.pack(side="left", fill="both", expand=True)
        self.ids, self.rows, self.sel, self.thumbs = [], {}, [], {}
        self.mode, self.top, self.pivot, self.hover, self.due = "detail", 0, None, None, False
        import tkinter.font as tkfont
        self.fb, self.fs = tkfont.Font(root=parent, font=FONT_B), tkfont.Font(root=parent, font=FONT_S)
        self.fn = tkfont.Font(root=parent, font=FONT)
        c.bind("<Configure>", lambda e: self.redraw())
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<ButtonPress-3>", self._menu)
        c.bind("<Motion>", self._motion)
        c.bind("<Leave>", lambda e: self._set_hover(None))
        c.bind("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        c.bind("<Button-4>", lambda e: self._scroll(-1))
        c.bind("<Button-5>", lambda e: self._scroll(1))
        c.bind("<Delete>", lambda e: (on_delete(), "break")[1])
        c.bind("<Control-a>", lambda e: (self.selection_set(self.ids), "break")[1])

    # Treeview 와 같은 기능
    def exists(self, i):
        return i in self.rows

    def get_children(self):
        return tuple(self.ids)

    def selection(self):
        return tuple(self.sel)

    def selection_set(self, ids):
        ids = [ids] if isinstance(ids, str) else list(ids)
        self.sel = [i for i in ids if i in self.rows]
        if self.sel:
            self.pivot = self.sel[-1]
        self.redraw()

    def put(self, i, **row):
        """row: name, on, cur, state, tag, info, pct"""
        if i not in self.rows:
            self.ids.append(i)
        self.rows[i] = row
        self.redraw()

    def delete(self, i):
        if i in self.rows:
            self.ids.remove(i)
            del self.rows[i]
            self.thumbs.pop(i, None)
            self.sel = [x for x in self.sel if x != i]
            self.redraw()

    def see(self, i):
        if i in self.rows:
            k, n = self.ids.index(i), max(1, self.cv.winfo_height() // self.rh())
            if k < self.top:
                self.top = k
            elif k >= self.top + n:
                self.top = k - n + 1
            self.redraw()

    def set_mode(self, m):
        self.mode = m
        self.redraw()

    def set_thumb(self, i, im):
        if i in self.rows:
            W, H = px(72), px(48)
            box = Image.new("RGB", (W, H), (8, 9, 11))
            if im is not None:
                im = im.copy()
                im.thumbnail((W, H), Image.LANCZOS)
                box.paste(im, ((W - im.width) // 2, (H - im.height) // 2))
            self.thumbs[i] = ImageTk.PhotoImage(box, master=self)
            self.redraw()

    # 그리기
    def rh(self):
        return px(64) if self.mode == "detail" else px(31)

    def redraw(self):
        if not self.due:
            self.due = True
            self.after_idle(self._draw)

    def _fit(self, s, font, w, lines):
        out = []
        while s and len(out) < lines:
            if font.measure(s) <= w:
                out.append(s)
                return out
            if len(out) == lines - 1:           # 마지막 줄: 가운데를 줄여 끝(날짜·확장자)이 보이게
                a, b = len(s) // 2, len(s) // 2
                while a > 1 and font.measure(s[:a] + "…" + s[-b:]) > w:
                    if a >= b:
                        a -= 1
                    else:
                        b -= 1
                    b = max(1, b)
                out.append(s[:a] + "…" + s[-b:])
                return out
            k = len(s)
            while k > 1 and font.measure(s[:k]) > w:
                k -= 1
            cut = max(s.rfind(ch, 0, k) for ch in " _-.") + 1
            k = cut if cut > k * 0.85 else k
            out.append(s[:k].rstrip(" "))
            s = s[k:].lstrip(" ")
        return out

    def _draw(self):
        self.due = False
        c = self.cv
        c.delete("all")
        w, h, rh = c.winfo_width(), c.winfo_height(), self.rh()
        n = len(self.ids)
        fit = max(1, h // rh)
        self.top = max(0, min(self.top, n - fit))
        self.sb.set(self.top / max(1, n), min(1.0, (self.top + fit) / max(1, n)))
        if fit >= n:
            if self.sb.winfo_ismapped():
                self.sb.pack_forget()
        elif not self.sb.winfo_ismapped():
            self.sb.pack(side="right", fill="y", before=c)
        if not n:
            c.create_image(w / 2, h / 2 - px(30), image=icon("film", DIM, 40))
            c.create_text(w / 2, h / 2 + px(14), text="영상을 여기에\n끌어다 놓으세요", fill=SUB, font=FONT, justify="center")
            return
        det = self.mode == "detail"
        for k in range(self.top, min(n, self.top + fit + 1)):
            i, y = self.ids[k], (k - self.top) * rh
            r = self.rows[i]
            if i in self.sel or i == self.hover:
                col = SELROW if i in self.sel else "#262a32"
                c.create_rectangle(px(2), y + 2, w - px(3), y + rh - 2, fill=col, outline="")
            if r.get("cur"):
                c.create_rectangle(0, y + px(6), px(3), y + rh - px(6), fill=ACCENT, outline="")
            c.create_image(px(9), y + rh / 2, image=_check(bool(r.get("on"))), anchor="w")
            x = px(34)
            fg = TEXT if r.get("on") else DIM
            scol = self.STATES.get(r.get("tag"), SUB)
            if det:
                if i not in self.thumbs:
                    self.thumbs[i] = None
                    self.want_thumb(i)
                if self.thumbs[i]:
                    c.create_image(x, y + rh / 2, image=self.thumbs[i], anchor="w")
                else:
                    c.create_rectangle(x, y + px(8), x + px(72), y + rh - px(8), fill="#0d0f12", outline="")
                if r.get("len"):
                    tw = self.fs.measure(r["len"]) + px(6)
                    c.create_rectangle(x + px(72) - tw, y + rh - px(23), x + px(72), y + rh - px(8), fill="#0d0f12", outline="")
                    c.create_text(x + px(72) - tw / 2, y + rh - px(15.5), text=r["len"], fill=TEXT, font=("맑은 고딕", 8))
                x += px(81)
                f = self.fb if r.get("cur") else self.fn
                ls = self._fit(r["name"], f, w - x - px(8), 2)
                lh = f.metrics("linespace")
                sh = self.fs.metrics("linespace")
                y0 = y + (rh - lh * len(ls) - sh) / 2
                for q, s in enumerate(ls):
                    c.create_text(x, y0 + q * lh, text=s, anchor="nw", fill=fg, font=f)
                y1 = y0 + lh * len(ls)
                c.create_text(x, y1, text=r.get("state", ""), anchor="nw", fill=scol, font=self.fs)
                xi = x + self.fs.measure(r.get("state", "")) + px(8)
                if r.get("info") and xi + self.fs.measure(r["info"]) < w - px(6):
                    c.create_text(xi, y1, text=r["info"], anchor="nw", fill=DIM, font=self.fs)
            else:
                st = r.get("state", "")
                sw = self.fs.measure(st)
                f = self.fb if r.get("cur") else self.fn
                c.create_text(w - px(9), y + rh / 2, text=st, anchor="e", fill=scol, font=self.fs)
                c.create_text(x, y + rh / 2, text=self._fit(r["name"], f, w - x - sw - px(18), 1)[0], anchor="w", fill=fg,
                              font=f)
            if r.get("tag") == "busy" and r.get("pct"):
                c.create_rectangle(px(6), y + rh - px(3), px(6) + (w - px(12)) * min(1, r["pct"]), y + rh - 1, fill=ACCENT,
                                   outline="")

    def _yview(self, *a):
        n = len(self.ids)
        if a[0] == "moveto":
            self.top = int(round(float(a[1]) * n))
        else:
            self.top += int(a[1]) * (max(1, self.cv.winfo_height() // self.rh()) if a[2] == "pages" else 1)
        self.redraw()

    def _scroll(self, d):
        self.top += d * (1 if self.mode == "detail" else 3)
        self.redraw()

    def _at(self, y):
        k = self.top + int(y // self.rh())
        return self.ids[k] if 0 <= k < len(self.ids) and y >= 0 else None

    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self.redraw()

    def _motion(self, e):
        self._set_hover(self._at(e.y))
        self.cv.config(cursor="hand2" if self.hover else "")

    def _press(self, e):
        self.cv.focus_set()
        i = self._at(e.y)
        if i is None:
            return
        if e.x < px(32):
            self.on_check(i)
            return
        if e.state & 0x4:           # Ctrl
            self.sel = [x for x in self.sel if x != i] if i in self.sel else self.sel + [i]
            self.pivot = i
        elif e.state & 0x1 and self.pivot in self.rows:     # Shift
            a, b = sorted((self.ids.index(self.pivot), self.ids.index(i)))
            self.sel = self.ids[a:b + 1]
        else:
            self.sel, self.pivot = [i], i
        self.redraw()
        self.on_select()

    def _menu(self, e):
        i = self._at(e.y)
        if i is not None and i not in self.sel:
            self.sel, self.pivot = [i], i
            self.redraw()
        self.on_menu(e)
