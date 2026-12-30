"""비디오 컷 — 라이브 녹화 영상에서 대기·렉 멈춤·흐림·검은 화면을 찾아 확인 후 잘라내는 프로그램
화면: 위 프리뷰 + 오른쪽 구간 목록 · 아래 타임라인(끌어서 이동/구간 경계 조절)"""
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageTk

import analyzer
import shade
import exporter
import fftools
import player as playmod
import repair
import layout
import updater
import history
import errlog
import ui
from version import VERSION

APP_NAME = "비디오 컷"
FONT = ("맑은 고딕", 10)
FONT_B = ("맑은 고딕", 10, "bold")
FONT_S = ("맑은 고딕", 9)
FONT_T = ("Consolas", 13, "bold")
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".ts", ".flv", ".m4v", ".avi", ".webm")

# 색 (어두운 편집기 느낌)
BG = ui.BG
PANEL = ui.PANEL
PANEL2 = ui.PANEL2
LINE = ui.LINE
TEXT = ui.TEXT
SUB = ui.SUB
ACCENT = ui.ACCENT
ACCENT_D = ui.ACCENT_D
TL_BG = "#121418"
RULER_BG = "#1a1d22"
PLAYHEAD = "#ff4d5e"

# 타임라인 배치
RULER_H = 26
LANE_Y = 34
LANE_H = 72
CROP_Y = LANE_Y + LANE_H + 7      # 크롭 구간 줄
CROP_H = 26
CROP_COLS = ("#3d8bd9", "#8a6fe0", "#d9669a", "#3aa6a0", "#c98a3a", "#6d8f3f")     # 구간마다 다른 색
RES_Y = CROP_Y + CROP_H + 7
RES_H = 8
TL_H = RES_Y + RES_H + 9
EDGE_PX = 7

if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:
    TkinterDnD = None
    DND_FILES = None

EXPORT_MODES = [
    ("auto", "자동 (H.265 원본은 무손실)"),
    ("copy", "무손실 (빠름 · 키프레임 기준)"),
    ("encode", "H.265 인코딩 (정확하게 자름)"),
]
PREVIEW_Q = [("1/4", 0.25), ("1/2", 0.5), ("1:1", 1.0)]
SPEEDS = [("0.5x", 0.5), ("1x", 1.0), ("2x", 2.0), ("4x", 4.0)]
HANGUL_KEYS = {"ㅌ": "x", "ㅑ": "i", "ㅐ": "o", "ㅁ": "a", "ㅊ": "c"}


# ── 설정 ──
def settings_file():
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    d = os.path.join(base, "VideoCut")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")


def load_settings():
    s = dict(analyzer.DEFAULTS)
    s.update({"quality": 24, "encoder": "auto", "export_mode": "auto", "geometry": "1560x940",
              "preview_q": "1/2", "darken": True, "skip_cut": False, "sound": True, "speed": "1x"})
    for p in (settings_file(), settings_file() + ".bak"):
        try:
            with open(p, encoding="utf-8") as f:
                s.update(json.load(f))
            break
        except Exception:
            continue            # 저장 중 꺼져 깨졌으면 바로 앞 저장본으로
    return s


def save_settings(s):
    # 임시 파일에 다 쓴 뒤 바꿔치기 → 쓰는 도중 꺼져도 목록이 날아가지 않음
    p = settings_file()
    try:
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        if os.path.isfile(p):
            os.replace(p, p + ".bak")
        os.replace(p + ".tmp", p)
    except Exception as e:
        errlog.write("설정 저장", f"{type(e).__name__}: {e}", exc=e)


def segs_file(path, fps):
    return analyzer.cache_path(path, fps)[:-4] + ".segs.json"


def _found_runs(path, a, name, find, job, only_saved, what):
    """영상 장면을 직접 확인해 찾은 구간. 영상마다 한 번만 찾고 결과를 저장해 둠. 못 찾았으면 None"""
    fn = analyzer.cache_path(path, int(a.fps))[:-4] + name
    try:
        with open(fn, encoding="utf-8") as f:
            return [tuple(x) for x in json.load(f)]
    except (OSError, ValueError, TypeError):
        pass
    if only_saved:
        return None
    try:
        runs = find()
    except Exception as e:
        if job is not None and job.cancelled:
            raise
        errlog.write(what, str(e) or type(e).__name__, path=path, exc=e)
        return None
    try:
        with open(fn + ".tmp", "w", encoding="utf-8") as f:
            json.dump(runs, f)
        os.replace(fn + ".tmp", fn)
    except OSError:
        pass
    return runs


SHADE_FILE, TICKET_FILE = ".shade2.json", ".ticket.json"


def shade_runs(path, a, info, settings, job=None, progress=None, only_saved=False):
    """알림창을 내린 구간 [(시작, 끝)]"""
    if not settings.get("shade_on", True):
        return []
    return _found_runs(path, a, SHADE_FILE, lambda: shade.find(path, info, a, job=job, progress=progress),
                       job, only_saved, "알림창 가림 찾기") or []


def ticket_times(path, a, info, settings, job=None, progress=None, only_saved=False):
    """티켓방 구간 [(시작, 끝, 확실함)]. None 이면 썸네일로만 찾은 값을 씀"""
    if not settings.get("ticket_on", True):
        return []
    return _found_runs(path, a, TICKET_FILE,
                       lambda: analyzer.ticket_exact(path, a, info["duration"], job=job, progress=progress),
                       job, only_saved, "티켓방 시작·끝 맞추기")


def load_or_detect(path, a, info, settings, keep_saved=True, upgrade=True, job=None, progress=None):
    """저장된 구간을 읽거나 새로 찾음 → (구간, 저장본이었는지, 새로 더한 수)
    예전 버전에서 확인한 영상은 고친 내용을 그대로 두고 새로 생긴 기능(티켓방·알림창)만 한 번 더해 줌
    (지운 뒤 다시 생기지 않게 표시 파일을 남김)"""
    duration = info["duration"]
    sf = segs_file(path, int(a.fps))
    segs = None
    if keep_saved and os.path.isfile(sf):
        try:
            with open(sf, encoding="utf-8") as f:
                segs = json.load(f)
        except Exception:
            segs = None
    restored, added, tidy = segs is not None, 0, False
    # 1.0.28~1.0.31 은 알림창을 잘못 찾아 멀쩡한 장면을 잘랐음 → 내보내다 멈춘 영상이라도 바로잡음
    wrong = [g for g in segs if g.get("kind") == "shade" and g.get("auto", True)] if restored and not os.path.isfile(
        sf + ".s2") else []
    if restored and not upgrade and not wrong:
        return segs, True, 0
    todo = [k for k, on in ((".tk", "ticket_on"), (".s2", "shade_on"), (".t4", "ticket_on"))
            if settings.get(on, True) and not (restored and os.path.isfile(sf + k))]
    if ".tk" in todo or ".t4" in todo or not restored:
        times = ticket_times(path, a, info, settings, job, progress)
    if not restored:
        segs = analyzer.detect(a, duration, settings, tickets=times)
    elif ".t4" in todo:
        # 짧은 '흐림 의심'은 너무 자주 떠서 이제 표시하지 않음 (직접 자르기로 바꾼 것은 그대로)
        n0 = len(segs)
        segs = [g for g in segs if not (g.get("kind") == "blur2" and not g.get("cut") and g.get("auto", True)
                                        and g["end"] - g["start"] < analyzer.SUSPECT_MIN)]
        tidy = len(segs) != n0
        if ".tk" in todo:
            added += analyzer.add_tickets(segs, a, duration, times)
        else:                                   # 조각나거나 시작·끝이 어긋난 티켓방 맞추기
            added += analyzer.mend_tickets(segs, a, duration, times)
    if wrong:
        segs = [g for g in segs if not any(g is w for w in wrong)]
        # 그 자리에 있다가 지워졌던 멈춤·흐림 구간은 되살림
        for g in analyzer.detect(a, duration, dict(settings, ticket_on=False)):
            if any(g["start"] >= w["start"] - 0.7 and g["end"] <= w["end"] + 0.7 for w in wrong) and not any(
                    x["start"] < g["end"] and x["end"] > g["start"] for x in segs):
                segs.append(g)
        segs.sort(key=lambda g: g["start"])
        added += len(wrong)
        tidy = True
    if ".s2" in todo:
        runs = shade_runs(path, a, info, settings, job, progress)
        if restored and os.path.isfile(sf + ".sh"):     # 전에 찾았던 자리만 (사용자가 지운 곳은 다시 안 만듦)
            runs = [r for r in runs if any(w["start"] < r[1] and w["end"] > r[0] for w in wrong)]
            shade.add(segs, runs)
        else:
            added += shade.add(segs, runs)
    if wrong and ".s2" not in todo:
        todo.append(".s2")
    try:
        if added or tidy or not restored:
            with open(sf + ".tmp", "w", encoding="utf-8") as f:
                json.dump(segs, f, ensure_ascii=False)
            os.replace(sf + ".tmp", sf)
        for k in todo:
            open(sf + k, "w").close()
    except OSError:
        pass
    return segs, restored, added


def hex_rgb(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def apply_theme(root):
    ui.init(root)
    ui.theme(root)


def btn(parent, text, cmd, style="Tool.TButton", **kw):
    return ttk.Button(parent, text=text, command=cmd, style=style, takefocus=0, **kw)


class App:
    def __init__(self, root):
        self.root = root
        self.s = load_settings()
        self.path = None
        self.info = None
        self.analysis = None
        self.segs = []
        self.sel = None
        self.job = None          # 내보내기 작업
        self.fg_job = None       # 지금 보는 영상 분석
        self.exporting = False
        self.items = []          # 영상 목록 [{path, include, reviewed, state, pct, dur}]
        self.aw_queue = []       # 백그라운드 분석 대기
        self.aw_lock = threading.Lock()
        self.aw_thread = None
        self.aw_job = None
        self.aw_current = None
        self.pl_queue = []       # 길이·형식 읽기 대기 (한꺼번에 띄우지 않고 차례로)
        self.pl_running = False
        self.cnt_due = False
        self.batch_only = False
        self.fg_path = None
        self.crop = None         # 지금 영상의 자동 크롭 계획
        self.csel = None         # 고른 크롭 구간
        self.last_kind = "cut"    # 마지막으로 고른 것 (Del 키가 지울 대상)
        self.undo_st, self.redo_st, self.snap = [], [], None     # 실행 취소
        self.th_queue, self.th_run = [], False
        self.q = []
        self.view = (0.0, 1.0)
        self.t = 0.0
        self.slot = playmod.FrameSlot()
        self.player = playmod.Player(self.slot)
        self.scrub = playmod.Scrubber(self.slot)
        self.shown_seq = 0
        self.frames_shown = 0
        self.last_img = None
        self.photo = None
        self.drag = None
        self.lane_photo = None

        root.title(f"{APP_NAME} {VERSION}")
        try:
            root.iconbitmap(default=os.path.join(fftools.app_dir(), "icon.ico"))
        except Exception:
            pass
        if self.s.get("ui_ver", 0) < 2:         # 새 화면: 영상 목록을 왼쪽에 (원하면 설정에서 위로)
            self.s["ui_ver"] = 2
            self.s["queue_pos"] = "left"
            for k in ("sash_top", "sash_left"):
                self.s.pop(k, None)
        root.geometry(self.s.get("geometry", "1560x940"))
        root.minsize(1240, 780)
        apply_theme(root)
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self._poll)
        root.after(16, self._display_loop)
        threading.Thread(target=self._quiet_check, daemon=True).start()
        threading.Thread(target=analyzer.clean_temp, daemon=True).start()
        root.after(8000, self._recheck_missing)
        root.after(300, self._restore_queue)
        root.after(150, self._fit_panels)
        if not fftools.available():
            self.status("FFmpeg 를 찾지 못했습니다. 프로그램을 다시 설치해주세요.")

    # ════════════════ 화면 구성 ════════════════
    def _build(self):
        r = self.root
        px, B = ui.px, ui.button
        r.grid_columnconfigure(0, weight=1)
        r.grid_rowconfigure(1, weight=1)
        self.dark_var = tk.BooleanVar(value=bool(self.s.get("darken", True)))
        self.skip_var = tk.BooleanVar(value=bool(self.s.get("skip_cut", False)))
        self.sound_var = tk.BooleanVar(value=bool(self.s.get("sound", True)))
        self.speed_var = tk.StringVar(value=self.s.get("speed", "1x"))
        self.pq_var = tk.StringVar(value=self.s.get("preview_q", "1/2"))
        self.mode_var = tk.StringVar(value=dict(EXPORT_MODES).get(self.s.get("export_mode", "auto")))
        self.q_var = tk.IntVar(value=int(self.s.get("quality", 24)))
        self.dir_var = tk.StringVar(value=self.s.get("out_dir", ""))
        self.crop_var = tk.BooleanVar(value=bool(self.s.get("auto_crop", True)))

        # ── 위 막대: 화면 전환 / 더보기 / 내보내기 ──
        top = ttk.Frame(r, style="Panel.TFrame", padding=(px(12), px(8)))
        top.grid(row=0, column=0, sticky="ew")
        self.tab_edit = B(top, lambda: self.show_page("edit"), "편집", "cut", style="TabOn.TButton")
        self.tab_edit.pack(side="left")
        self.tab_fix = B(top, lambda: self.show_page("fix"), "깨진 영상 복구", "wrench", style="Tab.TButton")
        self.tab_fix.pack(side="left", padx=(px(4), px(14)))
        self.export_btn = B(top, self.open_export, "내보내기", "export", style="Accent.TButton")
        self.export_btn.pack(side="right")
        self.more_btn = B(top, self.open_more, ic="menu", style="Icon.TButton", tip="변환 기록 · 오류 기록 · 업데이트 · 설정")
        self.more_btn.pack(side="right", padx=(px(6), px(10)))
        # 알릴 것이 있을 때만 나타나는 버튼
        self.upd_btn = B(top, lambda: UpdateDialog(self), "업데이트 확인", style="On.TButton")
        self.err_btn = B(top, self.open_errlog, "오류 기록", style="Warn.TButton")
        self.err_new = 0
        errlog.VERSION = VERSION
        errlog._listeners.append(lambda where, msg: self.post("errlog"))

        # ── 가운데: 목록 | 프리뷰 | 구간 ──
        body = ttk.Frame(r, style="TFrame")
        body.grid(row=1, column=0, sticky="nsew", pady=(px(5), 0))
        self.page_body = body
        mid = ttk.PanedWindow(body, orient="horizontal")
        self.page_mid = body
        self.page = "edit"
        left = ttk.Frame(mid, style="Panel.TFrame")
        right = ttk.Frame(mid, style="Panel.TFrame", width=px(360))
        mid.add(left, weight=4)
        mid.add(right, weight=0)
        self.page_midpw = mid

        nb = ttk.Frame(left, style="Panel.TFrame", padding=(px(12), px(7)))
        nb.pack(fill="x")
        self.file_sub = ttk.Label(nb, text="", style="Sub.TLabel")
        self.file_sub.pack(side="right")
        self.file_lbl = ttk.Label(nb, text="", style="Name.TLabel")
        self.file_lbl.pack(side="left", fill="x", expand=True)

        tr = ttk.Frame(left, style="Panel.TFrame", padding=(px(12), px(7)))
        tr.pack(side="bottom", fill="x")
        self.pv = tk.Canvas(left, bg="#000000", highlightthickness=0, cursor="arrow")
        self.pv.pack(fill="both", expand=True)
        self.pv_img = self.pv.create_image(0, 0, anchor="center")
        self.pv_msg = self.pv.create_text(0, 0, text="영상을 열거나 끌어다 놓으세요", fill=SUB, font=("맑은 고딕", 14))
        self.pv_badge_bg = self.pv.create_rectangle(0, 0, 0, 0, fill="#c62838", outline="", state="hidden")
        self.pv_badge = self.pv.create_text(0, 0, text="", fill="white", font=FONT_B, anchor="nw", state="hidden")
        self.pv_frame = self.pv.create_rectangle(0, 0, 0, 0, outline="#c62838", width=3, state="hidden")
        self.pv.bind("<Configure>", lambda e: self._layout_preview())
        self.pv.bind("<ButtonPress-1>", self._pv_press)
        self.pv.bind("<B1-Motion>", self._pv_motion)
        self.pv.bind("<ButtonRelease-1>", self._pv_release)
        self.pv.bind("<Motion>", self._pv_hover)
        self.crop_draw = False
        self.pv_geom = None
        self.pv_drag = None
        # 크롭 영역을 그릴 때만 프리뷰 위에 뜨는 막대
        self.cropbar = cb = ttk.Frame(self.pv, style="Panel.TFrame", padding=(px(10), px(6)))
        self.cropbar_lbl = ttk.Label(cb, text="", style="Panel.TLabel")
        self.cropbar_lbl.pack(side="left", padx=(0, px(12)))
        B(cb, self._crop_whole, "영상 전체에 적용", "whole", tip="이 영역을 처음부터 끝까지 하나로 씁니다 (다른 크롭 구간은 없어짐)").pack(
            side="left", padx=(0, px(6)))
        B(cb, self.toggle_crop_draw, "완료", "keep", style="Accent.TButton").pack(side="left")

        # 재생 막대
        tl_ = ttk.Frame(tr, style="Panel.TFrame")
        tl_.pack(side="left")
        self.time_lbl = ttk.Label(tl_, text="00:00.0 / 00:00", style="Time.TLabel", width=18)
        self.time_lbl.pack(side="left")
        vb = ttk.Frame(tr, style="Panel.TFrame")
        vb.pack(side="right")
        self.view_btn = B(vb, lambda: self.view_pop.toggle(self.view_btn, up=True), "보기", "sliders", style="Flat.TButton",
                          tip="재생 속도 · 프리뷰 화질 · 어둡게 보기")
        self.view_btn.pack(side="right")
        self.snd_btn = B(vb, self._toggle_sound, ic="sound", style="Icon.TButton", tip="소리 켜기/끄기")
        self.snd_btn.pack(side="right", padx=px(4))
        mb = ttk.Frame(tr, style="Panel.TFrame")
        mb.pack()
        for ic, cmd, tip in (("prev", lambda: self.jump_seg(-1), "이전 구간  (↑)"), ("back", lambda: self.step(-1.0), "1초 뒤로  (←)"),
                             ("play", self.toggle_play, "재생 / 정지  (Space)"), ("fwd", lambda: self.step(1.0), "1초 앞으로  (→)"),
                             ("next", lambda: self.jump_seg(1), "다음 구간  (↓)")):
            b = B(mb, cmd, ic=ic, tip=tip, style="Play.TButton" if ic == "play" else "Icon.TButton", size=20)
            b.pack(side="left", padx=px(8 if ic == "play" else 3))
            if ic == "play":
                self.play_btn = b
        self.playing_icon = False
        self.view_pop = ui.Popover(r, self._build_view_pop)

        # ── 영상 목록 ──
        qp = ttk.Frame(body, style="Panel.TFrame", padding=(px(10), px(9), px(6), px(6)))
        self.qpanel = qp
        qh = ttk.Frame(qp, style="Panel.TFrame")
        qh.pack(fill="x", padx=(px(2), px(4)))
        ttk.Label(qh, text="영상 목록", style="Head.TLabel").pack(side="left")
        self.q_lbl = ttk.Label(qh, text="", style="Sub.TLabel")
        self.q_lbl.pack(side="left", padx=px(8))
        B(qh, self._list_menu, ic="menu", style="Icon.TButton", tip="목록에서 빼기 · 간단히/자세히 보기").pack(side="right")
        self.list_menu_at = qh
        B(qh, self.open_file, "추가", "plus", tip="영상 추가  (Ctrl+O)  ·  창에 끌어다 놓아도 됩니다").pack(side="right", padx=px(4))
        self.qtree = ui.FileList(qp, self._qtree_sel, self._qtree_check, self._want_thumb, self.remove_item, self._list_menu)
        self.qtree.pack(fill="both", expand=True, pady=(px(7), 0))

        # ── 오른쪽: 잘라낼 구간 / 크롭 구간 ──
        rp = ttk.Frame(right, style="Panel.TFrame", padding=(px(12), px(9), px(10), px(10)))
        rp.pack(fill="both", expand=True)
        rt = ttk.Frame(rp, style="Panel.TFrame")
        rt.pack(fill="x")
        self.side_btns = {}
        for key, txt, ic in (("cut", "잘라낼 구간", "cut"), ("crop", "크롭 구간", "crop")):
            b = B(rt, lambda k=key: self.show_side(k), txt, ic, style="Tab.TButton", size=16)
            b.pack(side="left", padx=(0, px(4)))
            self.side_btns[key] = b
        self.side = {}
        pc = self.side["cut"] = ttk.Frame(rp, style="Panel.TFrame")
        self.sum_lbl = ttk.Label(pc, text="영상을 열면 자동으로 찾습니다.", style="Sub.TLabel", justify="left")
        self.sum_lbl.pack(anchor="w", pady=(px(8), px(6)))
        cf = ttk.Frame(pc, style="Panel.TFrame")
        cf.pack(side="bottom", fill="x", pady=(px(8), 0))
        B(cf, lambda: self.all_cut(True), "모두 자르기", tip="찾은 구간을 전부 자르기로").pack(side="left")
        B(cf, lambda: self.all_cut(False), "모두 살리기", tip="전부 살리기로 (자르지 않음)").pack(side="left", padx=px(5))
        B(cf, self.redetect, "다시 찾기", "refresh", size=15, tip="지금 설정으로 처음부터 다시 찾기").pack(side="right")
        self.tree = self._side_tree(pc, (("kind", "종류", 120), ("start", "시작", 78), ("len", "길이", 68), ("act", "처리", 58)))
        self.tree.tag_configure("keep", foreground=ui.DIM)
        self.tree.bind("<<TreeviewSelect>>", self._tree_sel)

        pk = self.side["crop"] = ttk.Frame(rp, style="Panel.TFrame")
        self.crop_lbl = ttk.Label(pk, text="", style="Sub.TLabel", justify="left")
        self.crop_lbl.pack(anchor="w", pady=(px(8), px(6)))
        kf = ttk.Frame(pk, style="Panel.TFrame")
        kf.pack(side="bottom", fill="x", pady=(px(8), 0))
        for q, (txt, ic, cmd, tip) in enumerate((
                ("구간 추가", "plus", self.crop_add_here, "빨간 선 위치부터 새 크롭 구간을 만듭니다\n(타임라인 크롭 줄을 끌어도 만들어집니다)"),
                ("영역 그리기", "draw", self.toggle_crop_draw, "프리뷰에서 남길 영역을 정합니다  (C)"),
                ("여기서 나누기", "split", self.crop_split_here, "고른 구간을 빨간 선 위치에서 둘로 나눕니다"),
                ("켜기 / 끄기", "power", self.crop_toggle_sel, "고른 구간의 크롭을 켜거나 끕니다"),
                ("구간 지우기", "trash", self.crop_delete_sel, "고른 크롭 구간을 없앱니다"),
                ("모두 끄기", "x", self.crop_all_off, "이 영상의 크롭을 모두 끕니다"))):
            B(kf, cmd, txt, ic, tip=tip, size=15).grid(row=q // 2, column=q % 2, sticky="ew", padx=(0, px(5)), pady=(0, px(5)))
        kf.columnconfigure((0, 1), weight=1, uniform="k")
        self.ctree = self._side_tree(pk, (("name", "구간", 88), ("start", "시작", 70), ("end", "끝", 70), ("size", "크기", 84),
                                          ("on", "", 44)))
        self.ctree.tag_configure("off", foreground=ui.DIM)
        self.ctree.bind("<<TreeviewSelect>>", self._ctree_sel)
        self.ctree.bind("<Double-Button-1>", lambda e: self.csel is not None and not self.crop_draw and self.toggle_crop_draw())
        self.show_side("cut")

        # ── 타임라인 ──
        tlw = ttk.Frame(r, style="TFrame")
        tlw.grid(row=2, column=0, sticky="ew", pady=(px(5), 0))
        self.page_tl = tlw
        tb = ttk.Frame(tlw, style="Panel.TFrame", padding=(px(10), px(5)))
        tb.pack(fill="x")

        def sep():
            ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=px(7), pady=px(4))
        self.undo_btn = B(tb, self.undo, ic="undo", style="Icon.TButton", tip="실행 취소  (Ctrl+Z)")
        self.undo_btn.pack(side="left")
        self.redo_btn = B(tb, self.redo, ic="redo", style="Icon.TButton", tip="다시 실행  (Ctrl+Y)")
        self.redo_btn.pack(side="left")
        sep()
        self.toggle_btn = B(tb, self.toggle, "자르기", "cut", style="Flat.TButton", tip="고른 구간을 자를지 살릴지 바꾸기  (X)")
        self.toggle_btn.pack(side="left")
        for txt, ic, cmd, tip in (("구간 추가", "plus", self.add_here, "빨간 선 위치에 잘라낼 구간 만들기  (A)"),
                                  ("시작 맞춤", "in", lambda: self.set_edge_here("start"), "고른 구간의 시작을 빨간 선으로  (I)"),
                                  ("끝 맞춤", "out", lambda: self.set_edge_here("end"), "고른 구간의 끝을 빨간 선으로  (O)"),
                                  ("삭제", "trash", self.delete_seg, "고른 구간 표시 지우기  (Del)")):
            B(tb, cmd, txt, ic, style="Flat.TButton", tip=tip).pack(side="left", padx=(px(2), 0))
        sep()
        self.crop_btn = B(tb, self.toggle_crop_draw, "크롭 영역", "crop", style="Flat.TButton",
                          tip="프리뷰에서 남길 영역 정하기  (C)")
        self.crop_btn.pack(side="left")
        B(tb, self.crop_add_here, "크롭 구간 추가", "plus", style="Flat.TButton",
          tip="빨간 선 위치부터 새 크롭 구간 만들기\n(크롭 줄을 끌어도 만들어집니다)").pack(side="left", padx=(px(2), 0))
        B(tb, lambda: self._set_view(0, self._dur()), ic="fit", style="Icon.TButton", tip="전체 보기  (타임라인 두 번 클릭)").pack(
            side="right")
        B(tb, lambda: self._zoom_center(1 / 1.5), ic="plus", style="Icon.TButton", tip="확대  (휠 위로)").pack(side="right")
        B(tb, lambda: self._zoom_center(1.5), ic="minus", style="Icon.TButton", tip="축소  (휠 아래로)").pack(side="right")
        self.leg_btn = B(tb, lambda: self.leg_pop.toggle(self.leg_btn, up=True), "색 도움말", "palette", style="Flat.TButton",
                         tip="타임라인 색이 무슨 뜻인지 보기")
        self.leg_btn.pack(side="right", padx=px(8))
        self.leg_pop = ui.Popover(r, self._build_legend)

        tf = ttk.Frame(tlw, style="TFrame")
        tf.pack(fill="x")
        lab = tk.Canvas(tf, width=px(58), height=TL_H, bg=PANEL, highlightthickness=0)
        lab.pack(side="left")
        for y, ic, txt in ((LANE_Y + LANE_H / 2, "film", "영상"), (CROP_Y + CROP_H / 2, "crop", "크롭")):
            if ic == "film":
                lab.create_image(px(29), y - px(9), image=ui.icon(ic, SUB, 20))
                lab.create_text(px(29), y + px(12), text=txt, fill=SUB, font=FONT_S)
            else:
                lab.create_image(px(15), y, image=ui.icon(ic, SUB, 15))
                lab.create_text(px(39), y, text=txt, fill=SUB, font=FONT_S)
        self.tl = tk.Canvas(tf, height=TL_H, bg=TL_BG, highlightthickness=0)
        self.tl.pack(side="left", fill="x", expand=True)
        self.hbar = ttk.Scrollbar(tlw, orient="horizontal", command=self._scroll_view)
        self.hbar.pack(fill="x", padx=(px(58), 0))
        self.tl.bind("<Configure>", lambda e: self.draw_timeline())
        self.tl.bind("<ButtonPress-1>", self._tl_press)
        self.tl.bind("<B1-Motion>", self._tl_motion)
        self.tl.bind("<ButtonRelease-1>", self._tl_release)
        self.tl.bind("<Motion>", self._tl_hover)
        self.tl.bind("<Double-Button-1>", self._tl_double)
        self.tl.bind("<ButtonPress-3>", self._r_press)
        self.tl.bind("<B3-Motion>", self._r_motion)
        self.tl.bind("<ButtonRelease-3>", self._r_release)
        self.tl.bind("<MouseWheel>", self._tl_wheel)
        self.tl.bind("<Shift-MouseWheel>", lambda e: self._pan(-1 if e.delta > 0 else 1))
        self.tl.bind("<Button-4>", lambda e: self._zoom_at(e.x, 0.8))
        self.tl.bind("<Button-5>", lambda e: self._zoom_at(e.x, 1.25))

        # ── 아래 상태줄 ──
        bot = ttk.Frame(r, style="Panel.TFrame", padding=(px(12), px(5)))
        bot.grid(row=3, column=0, sticky="ew", pady=(1, 0))
        self.cancel_btn = btn(bot, "중지", self.cancel, state="disabled")
        self.cancel_btn.pack(side="right")
        self.pause_btn = btn(bot, "일시정지", self.toggle_job_pause, state="disabled", width=9)
        self.pause_btn.pack(side="right", padx=(0, px(5)))
        self.prog = ttk.Progressbar(bot, maximum=1000, length=px(260))
        self.prog.pack(side="right", padx=px(12))
        self.status_lbl = ttk.Label(bot, text="준비", style="Panel.TLabel", width=10)
        self.status_lbl.pack(side="left", fill="x", expand=True)

        self._build_export()
        self._apply_qpos()
        self.set_qview(self.s.get("queue_view", "detail"), save=False)
        self._build_fix_page(r)
        self._snd_icon()
        self._undo_btns()

        if TkinterDnD and DND_FILES:
            try:
                r.drop_target_register(DND_FILES)
                r.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass
        r.bind_all("<Key>", self._on_key)
        r.bind_all("<Control-o>", lambda e: self.open_file())

    def _side_tree(self, parent, cols):
        f = ttk.Frame(parent, style="Panel.TFrame")
        f.pack(fill="both", expand=True)
        first, rest = cols[0], cols[1:]
        t = ttk.Treeview(f, columns=[c[0] for c in rest], show="tree headings", selectmode="browse", height=5)
        t.heading("#0", text=" " + first[1], anchor="w")
        t.column("#0", width=ui.px(first[2]), minwidth=ui.px(first[2] - 20), anchor="w")
        for c, txt, w in rest:
            t.heading(c, text=txt)
            t.column(c, width=ui.px(w), minwidth=ui.px(w - 16), anchor="center", stretch=False)
        ttk.Style().layout("Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.image", {"side": "left", "sticky": ""}), ("Treeitem.text", {"sticky": "nswe"})]})])
        ttk.Style().configure("Treeview.Item", padding=(ui.px(6), 0))
        sb = ttk.Scrollbar(f, orient="vertical", command=t.yview)

        def bar(lo, hi):                # 다 보이면 스크롤바 숨김
            sb.set(lo, hi)
            if float(lo) <= 0 and float(hi) >= 1:
                sb.pack_forget()
            elif not sb.winfo_ismapped():
                sb.pack(side="right", fill="y", before=t)
        t.configure(yscrollcommand=bar)
        t.pack(side="left", fill="both", expand=True)
        return t

    def show_side(self, key):
        self.side_now = key
        for k, f in self.side.items():
            f.pack_forget()
            self.side_btns[k].configure(style="TabOn.TButton" if k == key else "Tab.TButton",
                                        image=ui.icon({"cut": "cut", "crop": "crop"}[k], ACCENT if k == key else SUB, 16))
        self.side[key].pack(fill="both", expand=True)

    # ── 팝업들 ──
    def _build_view_pop(self, f):
        def row(i, txt, w):
            ttk.Label(f, text=txt, style="Panel.TLabel").grid(row=i, column=0, sticky="w", padx=(0, ui.px(16)), pady=ui.px(5))
            w.grid(row=i, column=1, sticky="w")
        row(0, "재생 속도", ui.segmented(f, self.speed_var, [k for k, _ in SPEEDS], lambda: self._opt_changed(restart=True)))
        row(1, "프리뷰 화질", ui.segmented(f, self.pq_var, [k for k, _ in PREVIEW_Q], lambda: self._opt_changed(restart=True)))
        for i, (txt, v) in enumerate((("잘릴 부분 어둡게 보기", self.dark_var), ("잘릴 부분 건너뛰고 재생", self.skip_var))):
            ttk.Checkbutton(f, text=txt, variable=v, takefocus=0, command=self._opt_changed).grid(
                row=2 + i, column=0, columnspan=2, sticky="w", pady=(ui.px(6), 0))

    LEGEND = (("start", "라이브 시작 전 대기"), ("freeze", "렉 걸려 멈춘 부분"), ("wait", "길게 멈춘 대기 화면"),
              ("blur", "흐리게 가려진 부분"), ("ticket", "티켓 쇼 초대 화면"), ("shade", "알림창을 내린 부분"),
              ("black", "까만 화면"), ("end", "라이브가 끝난 뒤"), ("manual", "직접 추가한 구간"))

    def _build_legend(self, f):
        px = ui.px
        ttk.Label(f, text="타임라인 색 도움말", style="Head.TLabel").grid(row=0, column=0, columnspan=4, sticky="w",
                                                                  pady=(0, px(8)))

        def line(row, col, img, name, desc):
            ttk.Label(f, image=img, style="Panel.TLabel").grid(row=row, column=col, padx=(0, px(8)), pady=px(4))
            ttk.Label(f, text=name, style="Panel.TLabel").grid(row=row, column=col + 1, sticky="w", padx=(0, px(14)))
            ttk.Label(f, text=desc, style="Sub.TLabel").grid(row=row, column=col + 2, sticky="w")
        for i, (k, desc) in enumerate(self.LEGEND):
            line(1 + i, 0, ui.chip(analyzer.KIND_COLORS[k], 16, 16), analyzer.KINDS[k], desc)
        n = 1 + len(self.LEGEND)
        ttk.Separator(f).grid(row=n, column=0, columnspan=4, sticky="ew", pady=px(8))
        for i, (img, name, desc) in enumerate((
                (ui.chip("#ffffff", 16, 16, dash=True), "점선 테두리", "살리기로 둔 구간 (자르지 않음)"),
                (ui.chip(CROP_COLS[0], 16, 16), "크롭 줄", "구간마다 번호와 색이 다름"),
                (ui.chip("#2b8a5d", 16, 8), "맨 아래 초록", "저장될 부분"),
                (ui.chip("#5a2a30", 16, 8), "맨 아래 빨강", "잘려 나갈 부분"))):
            line(n + 1 + i, 0, img, name, desc)

    def _build_export(self):
        self.exp_pop = ui.Popover(self.root, self._export_body)

    def _export_body(self, f):
        px = ui.px
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="내보내기", style="Head.TLabel").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, px(8)))

        def lab(i, t):
            ttk.Label(f, text=t, style="Panel.TLabel").grid(row=i, column=0, sticky="nw", padx=(0, px(14)), pady=px(7))
        lab(1, "방식")
        mf = ttk.Frame(f, style="Panel.TFrame")
        mf.grid(row=1, column=1, columnspan=2, sticky="w", pady=px(3))
        for _, t in EXPORT_MODES:
            ttk.Radiobutton(mf, text=t, value=t, variable=self.mode_var, takefocus=0).pack(anchor="w")
        lab(2, "화질")
        qf = ttk.Frame(f, style="Panel.TFrame")
        qf.grid(row=2, column=1, columnspan=2, sticky="w", pady=px(4))
        ttk.Spinbox(qf, from_=16, to=36, textvariable=self.q_var, width=5).pack(side="left")
        ttk.Label(qf, text="숫자가 낮을수록 화질이 좋고 용량이 커짐 (인코딩 때만)", style="Sub.TLabel").pack(side="left", padx=px(8))
        lab(3, "저장 폴더")
        ttk.Entry(f, textvariable=self.dir_var, width=36).grid(row=3, column=1, sticky="ew", pady=px(4))
        ui.button(f, self.pick_dir, "선택", "folder", size=16).grid(row=3, column=2, padx=(px(6), 0))
        df = ttk.Frame(f, style="Panel.TFrame")
        df.grid(row=4, column=1, columnspan=2, sticky="ew")
        ttk.Label(df, text="비워 두면 원본과 같은 폴더 · 이름 뒤에 '_편집'", style="Sub.TLabel").pack(side="left")
        ui.button(df, lambda: self.dir_var.set(""), "비우기", style="QTab.TButton").pack(side="right")
        lab(5, "크롭")
        ttk.Checkbutton(f, text="크롭 구간 적용 (상태바·내비바 자르고 가운데로)", variable=self.crop_var, takefocus=0,
                        command=self._crop_opt).grid(row=5, column=1, columnspan=2, sticky="w", pady=px(4))
        ttk.Separator(f).grid(row=6, column=0, columnspan=3, sticky="ew", pady=px(12))
        bf = ttk.Frame(f, style="Panel.TFrame")
        bf.grid(row=7, column=0, columnspan=3, sticky="ew")
        self.one_btn = ui.button(bf, lambda: (self.exp_pop.hide(), self.export_current()), "지금 보는 영상만")
        self.one_btn.pack(side="left")
        self.all_btn = ui.button(bf, lambda: (self.exp_pop.hide(), self.export_all()), "체크한 영상 모두", "export",
                                 style="Accent.TButton")
        self.all_btn.pack(side="right")

    def open_export(self):
        self.exp_pop.toggle(self.export_btn)

    def open_more(self):
        m = ui.dark_menu(self.root)
        m.add_command(label="변환 기록", command=self.open_log)
        m.add_command(label=f"오류 기록 ({self.err_new})" if self.err_new else "오류 기록", command=self.open_errlog)
        m.add_separator()
        m.add_command(label="업데이트 확인", command=lambda: UpdateDialog(self))
        m.add_command(label="설정", command=lambda: SettingsDialog(self))
        self._drop(m, self.more_btn)

    def _drop(self, m, w):
        try:
            m.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height() + 4)
        finally:
            m.grab_release()

    def _list_menu(self, e=None):
        m = ui.dark_menu(self.root)
        n = len(self.qtree.selection())
        m.add_command(label=f"선택한 영상 빼기 ({n}개)", command=self.remove_item, state="normal" if n else "disabled")
        m.add_command(label="완료된 영상 빼기", command=self.clear_done)
        m.add_command(label="모두 빼기", command=self.clear_all)
        m.add_separator()
        m.add_command(label="모두 체크", command=lambda: self._check_all(True))
        m.add_command(label="모두 체크 해제", command=lambda: self._check_all(False))
        m.add_separator()
        simple = self.s.get("queue_view", "detail") == "simple"
        m.add_command(label="자세히 보기 (그림 있음)" if simple else "간단히 보기 (한 줄씩)",
                      command=lambda: self.set_qview("detail" if simple else "simple"))
        if e is not None:
            m.tk_popup(e.x_root, e.y_root)
            m.grab_release()
        else:
            self._drop(m, self.list_menu_at)

    def _check_all(self, on):
        for it in self.items:
            it["include"] = on
            self._qrow(it)
        self._save_queue()

    def _toggle_sound(self):
        self.sound_var.set(not self.sound_var.get())
        self._snd_icon()
        self._opt_changed(restart=True)

    def _snd_icon(self):
        on = self.sound_var.get()
        ui.set_icon(self.snd_btn, "sound" if on else "mute", TEXT if on else ui.DIM)

    def _play_icon(self, playing):
        if playing != self.playing_icon:
            self.playing_icon = playing
            ui.set_icon(self.play_btn, "pause" if playing else "play", size=20)

    # ── 목록 그림 (보이는 것만 차례로) ──
    def _want_thumb(self, path):
        with self.aw_lock:
            self.th_queue.append(path)
            if self.th_run:
                return
            self.th_run = True
        threading.Thread(target=self._thumb_loop, daemon=True).start()

    def _thumb_loop(self):
        while True:
            with self.aw_lock:
                if not self.th_queue:
                    self.th_run = False
                    return
                path = self.th_queue.pop(0)
            it = self._item(path)
            if not it or it["state"] == "missing":
                continue
            im = None
            try:
                fn = analyzer.cache_path(path, 0)[:-4] + ".jpg"
                if os.path.isfile(fn):
                    im = Image.open(fn).convert("RGB")
                else:
                    im = fftools.frame_at(path, (it.get("dur") or 60) * 0.3, width=240) or fftools.frame_at(path, 0.5, width=240)
                    if im:
                        im.save(fn, quality=80)
            except Exception:
                pass
            if im is not None:
                self.post("thumb", path, im)

    # ── 실행 취소 ──
    def _note(self):
        """바뀐 뒤마다 불러 이전 모습을 쌓아 둠"""
        if self.analysis is None:
            return
        cur = json.dumps([self.segs, (self.crop or {}).get("segs")])
        if self.snap is not None and cur != self.snap:
            self.undo_st = (self.undo_st + [self.snap])[-60:]
            self.redo_st = []
        self.snap = cur
        self._undo_btns()

    def _undo_reset(self):
        self.undo_st, self.redo_st, self.snap = [], [], None
        self._note()
        self._undo_btns()

    def _undo_btns(self):
        for b, st, ic in ((self.undo_btn, self.undo_st, "undo"), (self.redo_btn, self.redo_st, "redo")):
            b.config(state="normal" if st else "disabled")
            ui.set_icon(b, ic, TEXT if st else ui.DIM)

    def undo(self):
        self._time_travel(self.undo_st, self.redo_st, "되돌렸습니다.")

    def redo(self):
        self._time_travel(self.redo_st, self.undo_st, "다시 실행했습니다.")

    def _time_travel(self, src, dst, msg):
        if not src or self.analysis is None or self.drag or self.pv_drag:
            return
        dst.append(self.snap)
        self.snap = src.pop()
        self.segs, cs = json.loads(self.snap)
        if cs is not None and self.crop is not None:
            self.crop["segs"] = cs
        self.csel = None
        self.sel = None if not self.segs else min(self.sel or 0, len(self.segs) - 1)
        self._save_state()
        self._save_crop()
        self.refresh()
        self.show_at(self.t)
        self._undo_btns()
        self.status(msg)

    def _apply_qpos(self, pos=None):
        """영상 목록을 위(가로로 넓게) 또는 왼쪽(세로로 길게)에"""
        pos = pos or self.s.get("queue_pos", "left")
        old = getattr(self, "outer", None)
        if old is not None:
            for w in (self.qpanel, self.page_midpw):
                try:
                    old.forget(w)
                except Exception:
                    pass
            old.destroy()
        o = ttk.PanedWindow(self.page_body, orient="vertical" if pos == "top" else "horizontal")
        o.pack(fill="both", expand=True)
        o.bind("<ButtonRelease-1>", self._keep_sash)
        o.add(self.qpanel, weight=1)
        o.add(self.page_midpw, weight=5)
        self.qpanel.lift()
        self.page_midpw.lift()
        self.outer = o
        if old is not None:
            self.root.after(80, self._fit_panels)

    def set_qview(self, mode, save=True):
        """목록 보기: 자세히(그림·두 줄 이름) / 간단히(한 줄씩, 더 많이 보임)"""
        mode = "simple" if mode == "simple" else "detail"
        self.qtree.set_mode(mode)
        if save:
            self.s["queue_view"] = mode
            self._save_settings_only()

    def _r_press(self, e):
        self._rdrag = {"x": e.x, "view": self.view, "moved": False}

    def _r_motion(self, e):
        d = getattr(self, "_rdrag", None)
        if not d or not self.info:
            return
        dx = e.x - d["x"]
        if abs(dx) > 4:
            d["moved"] = True
        if d["moved"]:
            v0, v1 = d["view"]
            dt = -dx / max(1, self._w()) * (v1 - v0)
            self._set_view(v0 + dt, v1 + dt)
            self.tl.config(cursor="fleur")

    def _r_release(self, e):
        d = getattr(self, "_rdrag", None)
        self._rdrag = None
        self.tl.config(cursor="")
        if d and not d["moved"]:
            self._tl_menu(e)

    def _crop_opt(self):
        self.s["auto_crop"] = self.crop_var.get()
        self._save_settings_only()
        self._crop_refresh()
        self.draw_timeline()
        if self.last_img is not None and not self.player.playing:
            self._render(self.last_img, self.t)

    def _crop_rect(self, t):
        return layout.rect_at(self.crop, t, self.crop_var.get()) if self.crop else None

    def _load_crop(self, path, info, a):
        """분석이 끝난 영상의 자동 크롭 계획 (처음이면 찾아서 저장)"""
        def work():
            try:
                plan = layout.get(path, info, a)
            except Exception as e:
                errlog.write("자동 크롭", f"{type(e).__name__}: {e}", path=path, exc=e)
                plan = None
            self.post("crop", path, plan)
        threading.Thread(target=work, daemon=True).start()

    def _save_crop(self):
        if self.path and self.analysis and self.crop:
            self.crop["edited"] = True          # 손댄 크롭은 버전이 바뀌어도 다시 계산하지 않음
            layout.save(self.path, int(self.analysis.fps), self.crop)
        self._crop_refresh()
        self._note()

    def _saved_sash(self, pos, total):
        """직접 끌어서 맞춘 목록 크기 (창 크기 대비 비율로 기억)"""
        r = self.s.get("sash_" + pos)
        return int(total * r) if isinstance(r, (int, float)) and 0.08 < r < 0.8 else None

    def _keep_sash(self, _e=None):
        top = self.s.get("queue_pos", "left") == "top"
        total = self.outer.winfo_height() if top else self.outer.winfo_width()
        if total > 300:
            self.s["sash_top" if top else "sash_left"] = round(self.outer.sashpos(0) / total, 3)

    def _fit_panels(self):
        """켤 때 오른쪽 패널을 글자가 안 잘리는 폭·높이로 (화면 배율 반영)"""
        try:
            self.root.update_idletasks()
            sc = float(self.root.tk.call("tk", "scaling")) / 1.333
            tw = self.page_midpw.winfo_width()
            want = int(min(tw * 0.42, max(385 * sc, tw * 0.22)))
            if tw > 200:
                self.page_midpw.sashpos(0, tw - want)
            o = self.outer
            if self.s.get("queue_pos", "left") == "top":
                oh = o.winfo_height()
                if oh > 300:
                    o.sashpos(0, self._saved_sash("top", oh) or int(min(oh * 0.4, max(190 * sc, oh * 0.27))))
            else:
                ow = o.winfo_width()
                if ow > 600:
                    o.sashpos(0, self._saved_sash("left", ow) or int(min(ow * 0.3, max(330 * sc, ow * 0.21))))
                    self.root.update_idletasks()
                    tw = self.page_midpw.winfo_width()
                    want = int(min(tw * 0.42, max(385 * sc, tw * 0.25)))
                    if tw > 200:
                        self.page_midpw.sashpos(0, tw - want)
        except Exception:
            pass

    # ════════════════ 깨진 영상 복구 ════════════════
    def _build_fix_page(self, r):
        pg = ttk.Frame(r, style="Panel.TFrame", padding=(24, 18))
        self.page_fix = pg
        ttk.Label(pg, text="깨진 영상 복구", style="Head.TLabel", font=("맑은 고딕", 14, "bold")).pack(anchor="w")
        ttk.Label(pg, text="녹화가 갑자기 멈춰 재생되지 않는 영상(삼성 녹화 .pending-… 파일 등)을 고칩니다. "
                           "이름·확장자가 이상해도 그대로 넣으면 됩니다.", style="Sub.TLabel").pack(anchor="w", pady=(4, 14))
        rf = ttk.Frame(pg, style="Panel.TFrame")
        rf.pack(fill="x")
        ttk.Label(rf, text="기준 영상", style="Panel.TLabel", width=10).pack(side="left")
        self.ref_var = tk.StringVar(value=self.s.get("repair_ref", ""))
        ttk.Entry(rf, textvariable=self.ref_var).pack(side="left", fill="x", expand=True, padx=6)
        btn(rf, "선택", self.pick_ref).pack(side="left")
        ttk.Label(pg, text="같은 폰·같은 녹화 기능·같은 화질로 정상 저장된 영상 하나 (짧아도 됩니다). "
                           "한 번 정하면 계속 기억합니다.", style="Sub.TLabel").pack(anchor="w", padx=(86, 0), pady=(3, 12))
        lf = ttk.Frame(pg, style="Panel.TFrame")
        lf.pack(fill="both", expand=True)
        cols = ("name", "size", "state")
        self.ftree = ttk.Treeview(lf, columns=cols, show="headings", selectmode="extended", height=6)
        for c, t, w in zip(cols, ("파일", "크기", "상태"), (520, 100, 420)):
            self.ftree.heading(c, text=t)
            self.ftree.column(c, width=w, anchor="w" if c != "size" else "center", stretch=c != "size")
        fsb = ttk.Scrollbar(lf, orient="vertical", command=self.ftree.yview)
        self.ftree.configure(yscrollcommand=fsb.set)
        self.ftree.pack(side="left", fill="both", expand=True)
        fsb.pack(side="right", fill="y")
        self.ftree.tag_configure("done", foreground="#6fd3a3")
        self.ftree.tag_configure("err", foreground="#ff7b85")
        bf = ttk.Frame(pg, style="Panel.TFrame")
        bf.pack(fill="x", pady=(8, 0))
        btn(bf, "깨진 파일 추가", self.add_broken_dialog).pack(side="left")
        btn(bf, "빼기", self.remove_broken).pack(side="left", padx=4)
        btn(bf, "목록 비우기", self.clear_broken).pack(side="left")
        ttk.Label(bf, text="파일을 이 창에 끌어다 놓아도 됩니다.", style="Sub.TLabel").pack(side="left", padx=12)
        of = ttk.Frame(pg, style="Panel.TFrame")
        of.pack(fill="x", pady=(16, 0))
        ttk.Label(of, text="저장 폴더", style="Panel.TLabel", width=10).pack(side="left")
        self.fix_dir_var = tk.StringVar(value=self.s.get("repair_dir", ""))
        ttk.Entry(of, textvariable=self.fix_dir_var).pack(side="left", fill="x", expand=True, padx=6)
        btn(of, "선택", self.pick_fix_dir).pack(side="left")
        btn(of, "원본 폴더로", lambda: self.fix_dir_var.set("")).pack(side="left", padx=4)
        ttk.Label(pg, text="비워두면 깨진 파일과 같은 폴더에 '이름_복구.mp4'로 저장 (원본은 그대로 둡니다)",
                  style="Sub.TLabel").pack(anchor="w", padx=(86, 0), pady=(3, 0))
        cf = ttk.Frame(pg, style="Panel.TFrame")
        cf.pack(fill="x", pady=(14, 0))
        self.fix_add_var = tk.BooleanVar(value=bool(self.s.get("repair_add", True)))
        ttk.Checkbutton(cf, text="복구한 영상을 '편집' 목록에 자동으로 추가", variable=self.fix_add_var,
                        takefocus=0).pack(side="left")
        self.fix_btn = btn(cf, "복구 시작", self.start_repair, "Accent.TButton")
        self.fix_btn.pack(side="right")
        self.broken = []        # [{path, state, msg, out}]

    def show_page(self, page):
        if page == self.page:
            return
        self.page = page
        if page == "fix":
            self.pause()
            self.page_mid.grid_remove()
            self.page_tl.grid_remove()
            self.page_fix.grid(row=1, column=0, rowspan=2, sticky="nsew", pady=(1, 0))
        else:
            self.page_fix.grid_remove()
            self.page_mid.grid()
            self.page_tl.grid()
        self.tab_edit.config(style="TabOn.TButton" if page == "edit" else "Tab.TButton")
        self.tab_fix.config(style="TabOn.TButton" if page == "fix" else "Tab.TButton")

    def pick_ref(self):
        p = filedialog.askopenfilename(title="기준 영상 (정상 녹화 파일)",
                                       initialdir=os.path.dirname(self.ref_var.get()) or self.s.get("last_dir") or None,
                                       filetypes=[("영상 파일", " ".join("*" + x for x in VIDEO_EXT)), ("모든 파일", "*.*")])
        if p:
            self.ref_var.set(os.path.normpath(p))
            self._save_fix_settings()

    def pick_fix_dir(self):
        d = filedialog.askdirectory(title="복구 파일 저장 폴더", initialdir=self.fix_dir_var.get() or None)
        if d:
            self.fix_dir_var.set(os.path.normpath(d))
            self._save_fix_settings()

    def _save_fix_settings(self):
        self.s["repair_ref"] = self.ref_var.get().strip()
        self.s["repair_dir"] = self.fix_dir_var.get().strip()
        self.s["repair_add"] = self.fix_add_var.get()
        self._save_settings_only()

    def add_broken_dialog(self):
        paths = filedialog.askopenfilenames(title="깨진 영상 파일 추가", initialdir=self.s.get("last_dir") or None,
                                            filetypes=[("모든 파일", "*.*"), ("영상 파일", " ".join("*" + x for x in VIDEO_EXT))])
        if paths:
            self.add_broken(list(paths))

    def add_broken(self, paths):
        for p in paths:
            p = os.path.normpath(os.path.abspath(p))
            if not os.path.isfile(p) or any(b["path"] == p for b in self.broken):
                continue
            b = {"path": p, "state": "대기", "tag": ""}
            self.broken.append(b)
            self.ftree.insert("", "end", iid=p, values=(os.path.basename(p), f"{os.path.getsize(p) / 1048576:,.0f} MB",
                                                        "대기"))

    def _frow(self, b):
        if self.ftree.exists(b["path"]):
            self.ftree.item(b["path"], tags=(b.get("tag", ""),), values=(
                os.path.basename(b["path"]), self.ftree.item(b["path"], "values")[1], b["state"]))

    def remove_broken(self):
        if self.exporting:
            return
        for iid in self.ftree.selection():
            self.broken = [b for b in self.broken if b["path"] != iid]
            self.ftree.delete(iid)

    def clear_broken(self):
        if self.exporting:
            return
        self.broken = []
        self.ftree.delete(*self.ftree.get_children())

    def start_repair(self):
        if self.exporting:
            messagebox.showinfo(APP_NAME, "다른 작업(내보내기·복구)이 끝난 뒤 시작해주세요.")
            return
        todo = [b for b in self.broken if b["state"] != "완료"]
        if not todo:
            messagebox.showinfo(APP_NAME, "복구할 파일을 목록에 넣어주세요.")
            return
        self._save_fix_settings()
        ref = self.ref_var.get().strip()
        d = self.fix_dir_var.get().strip()
        self._set_exporting(True)
        self.job = fftools.Job()
        job = self.job
        plan = [(b["path"], repair.default_out(b["path"], d)) for b in todo]
        add = self.fix_add_var.get()

        def work():
            done = []
            for k, (src, out) in enumerate(plan):
                if job.cancelled:
                    break
                name = os.path.basename(src)
                self.post("fix", src, "복구 중...", "")
                try:
                    msg = repair.repair(src, ref, out, job,
                                        progress=lambda r, m, k=k: self.post("bprog", (k + r) / len(plan),
                                                                             f"[{k + 1}/{len(plan)}] {name} — {m}"))
                    self.post("fix", src, f"완료 → {os.path.basename(out)}  ·  {msg}", "done")
                    done.append(out)
                except Exception as e:
                    if not job.cancelled:
                        errlog.write("깨진 영상 복구", str(e) or type(e).__name__, path=src, exc=e)
                    if job.cancelled:
                        self.post("fix", src, "중지됨", "")
                        break
                    self.post("fix", src, "실패: " + str(e).splitlines()[0], "err")
                    self.post("fixerr", name, str(e))
            self.post("fix_done", done, add, job.cancelled)

        threading.Thread(target=work, daemon=True).start()

    # ════════════════ 작업 일시정지 ════════════════
    def toggle_job_pause(self):
        if not self.exporting or not self.job:
            return
        if self.job.paused:
            self.job.resume()
            self.pause_btn.config(text="일시정지")
            self.status("이어서 진행합니다.")
        else:
            self.job.pause()
            self.pause_btn.config(text="계속")
            self.status("일시정지했습니다. '계속'을 누르면 멈춘 곳에서 이어갑니다. (프로그램을 꺼도 다음에 이어서 할 수 있어요)")

    # ════════════════ 공용 ════════════════
    def status(self, msg):
        self.status_lbl.config(text=msg)

    def post(self, *m):
        self.q.append(m)

    def _poll(self):
        while self.q:
            m = self.q.pop(0)
            try:
                self._handle(m)
            except Exception as e:
                errlog.write("화면 처리", f"{type(e).__name__}: {e}", path=self.path, exc=e)
                self.status(f"오류: {e} (오류 기록에 남김)")
        self.root.after(80, self._poll)

    def _handle(self, m):
        kind = m[0]
        if kind == "aprog":
            path, r, msg = m[1], m[2], m[3]
            it = self._item(path)
            if it and it["state"] not in ("done", "paused", "exporting"):
                it["state"], it["pct"] = "analyzing", r
                self._qrow(it)
            if path == self.path:
                self.prog.config(value=int(r * 1000))
                self.status(msg)
        elif kind == "bprog":
            self.prog.config(value=int(m[1] * 1000))
            self.status(m[2])
        elif kind == "probed":
            self._on_probed(m[1], m[2])
        elif kind == "analyzed":
            self._on_analyzed(*m[1:])
        elif kind == "afail":
            path, msg = m[1], m[2]
            it = self._item(path)
            first = not (it and it.get("msg") == msg and it["state"] == "error")
            if it and it["state"] not in ("done", "paused", "exporting"):
                it["state"] = "error" if msg != "취소됨" else "wait"
                it["msg"] = msg
                self._qrow(it)
                if msg == "취소됨" and path != self.path and not self.exporting:
                    self.root.after(300, lambda p=path: self._item(p) and self._item(p)["state"] == "wait"
                                    and self.queue_analysis(p))   # 다른 영상으로 넘어가며 멈춘 분석은 뒤에서 다시
            if path == self.path:
                self.prog.config(value=0)
                self.status(msg.splitlines()[0])
                if msg != "취소됨" and first:
                    self._alert(f"{os.path.basename(path)}\n\n{msg}\n\n"
                                                   "녹화가 중간에 끊긴 파일이면 위쪽 '깨진 영상 복구'에서 고칠 수 있습니다.")
        elif kind == "item":
            it = self._item(m[1])
            if it:
                changed = "state" in m[2] and m[2]["state"] != it.get("state")
                it.update(m[2])
                self._qrow(it)
                if changed or "out" in m[2]:
                    self._save_queue()          # 진행 상황 바로 저장
        elif kind == "log_new":
            w = getattr(self, "log_win", None)
            if w is not None and w.winfo_exists() and w.state() != "withdrawn":
                w.reload()
        elif kind == "errlog":
            self.err_new += 1
            self.err_btn.config(text=f"오류 기록 ({self.err_new})")
            if not self.err_btn.winfo_ismapped():
                self.err_btn.pack(side="right", padx=(0, ui.px(6)), after=self.more_btn)
        elif kind == "batch_done":
            self._batch_done(m[1], m[2])
        elif kind == "fix":
            b = next((x for x in self.broken if x["path"] == m[1]), None)
            if b:
                b["state"] = "완료" if m[3] == "done" else m[2]
                b["tag"] = m[3]
                self._frow(b)
                if m[3] == "done":
                    self.ftree.set(b["path"], "state", m[2])
        elif kind == "crop":
            if m[1] == self.path:
                self.crop, self.csel = m[2], None
                self._crop_refresh()
                self._undo_reset()
                self.draw_timeline()
                n = len(layout.active_segs(self.crop))
                if n:
                    self.status(f"자동 크롭 구간 {n}개를 찾았습니다. 오른쪽 '크롭 구간'에서 고치거나 더할 수 있습니다.")
                if self.last_img is not None and not self.player.playing:
                    self._render(self.last_img, self.t)
        elif kind == "fixerr":
            self._alert(f"{m[1]}\n\n{m[2]}")
        elif kind == "fix_done":
            done, add, cancelled = m[1], m[2], m[3]
            self._set_exporting(False)
            self.prog.config(value=1000 if done else 0)
            self.status(f"복구 {'중지' if cancelled else '끝'} — 성공 {len(done)}개")
            if done and add:
                self.add_files(done, select=False)
                self.status(f"복구 끝 — {len(done)}개를 '편집' 목록에 추가했습니다.")
        elif kind == "thumb":
            self.qtree.set_thumb(m[1], m[2])
        elif kind == "upd":
            self.upd_btn.config(text=m[1])
            self.upd_btn.pack(side="right", padx=(0, ui.px(6)), after=self.more_btn)

    def _alert(self, msg):
        """오류 창 — 창이 떠 있는 동안에도 진행 표시·저장이 멈추지 않게 따로 띄움"""
        self.root.after(10, lambda: messagebox.showerror(APP_NAME, msg))

    def _set_exporting(self, b):
        self.exporting = b
        st = "disabled" if b else "normal"
        self.export_btn.config(state=st)
        self.one_btn.config(state=st)
        self.all_btn.config(state=st)
        self.fix_btn.config(state=st)
        self.pause_btn.config(state="normal" if b else "disabled", text="일시정지")
        self.cancel_btn.config(state="normal" if b else ("normal" if self.fg_job else "disabled"))
        self._update_export_btn()

    def _update_export_btn(self):
        n = sum(1 for it in self.items if it["include"] and it["state"] == "paused")
        go = n and not self.exporting
        self.export_btn.config(text=f" 이어서 내보내기 ({n})" if go else " 내보내기")
        on = sum(1 for it in self.items if it["include"])
        self.all_btn.config(text=f" 이어서 내보내기 ({n}개 멈춤)" if go else f" 체크한 영상 {on}개 내보내기")

    def _dur(self):
        return self.info["duration"] if self.info else 1.0

    def _quiet_check(self):
        try:
            info = updater.latest_release(timeout=8)
            if updater.is_newer(info["tag"], VERSION):
                self.post("upd", f"새 버전 {info['tag']} 있음!")
        except Exception:
            pass

    def _opt_changed(self, restart=False):
        self.s["darken"] = self.dark_var.get()
        self.s["skip_cut"] = self.skip_var.get()
        self.s["sound"] = self.sound_var.get()
        self.s["speed"] = self.speed_var.get()
        self.s["preview_q"] = self.pq_var.get()
        self._save_settings_only()
        if self.player.playing and restart:
            self.play(self.t)
        elif self.player.playing and not self.sound_var.get():
            self.play(self.t)
        elif not self.player.playing:
            if restart:
                self.show_at(self.t)
            elif self.last_img is not None:
                self._render(self.last_img, self.t)

    # ════════════════ 열기·분석 ════════════════
    def _on_drop(self, e):
        files = [f for f in self.root.tk.splitlist(e.data) if os.path.isfile(f)]
        if self.page == "fix":
            self.add_broken(files)
            return
        vids = [f for f in files if f.lower().endswith(VIDEO_EXT)] or files
        if vids:
            self.add_files(vids)

    def open_file(self, path=None):
        if self.page == "fix" and not path:
            self.add_broken_dialog()
            return
        if path:
            self.add_files([path])
            return
        paths = filedialog.askopenfilenames(
            title="영상 추가 (여러 개 선택 가능)", initialdir=self.s.get("last_dir") or None,
            filetypes=[("영상 파일", " ".join("*" + x for x in VIDEO_EXT)), ("모든 파일", "*.*")])
        if paths:
            self.add_files(list(paths))

    # ════════════════ 영상 목록 ════════════════
    def _item(self, path):
        return next((it for it in self.items if it["path"] == path), None)

    def _cached(self, path):
        try:
            return os.path.isfile(analyzer.cache_path(path, int(self.s.get("analysis_fps", 5))))
        except OSError:
            return False

    def add_files(self, paths, select=True, saved=None):
        """saved: 지난번 목록 정보 {경로: 저장값} — 완료·멈춤 상태를 그대로 살림"""
        saved = saved or {}
        have = {it["path"] for it in self.items}
        added = []
        for p in paths:
            p = os.path.normpath(os.path.abspath(p))
            x = saved.get(p)
            here = os.path.isfile(p)
            if p in have or (not here and x is None):
                continue
            have.add(p)
            it = {"path": p, "include": True, "reviewed": False, "state": "wait", "pct": 0.0, "dur": None}
            if not here:
                it.update(state="missing", saved=x)
            elif self._cached(p):
                it["state"] = "ready"
            if x is not None:
                it["include"] = x.get("include", True)
                it["reviewed"] = x.get("reviewed", False)
                it["out"] = x.get("out", "")
                if here and (x.get("done") or x.get("state") == "paused"):
                    it["state"] = "done" if x.get("done") else "paused"
                    it["pct"] = x.get("pct", 0.0)
                    if it["state"] == "paused" and it["out"]:     # 갑자기 꺼졌어도 실제로 끝낸 만큼 표시
                        it["pct"] = max(it["pct"], exporter.encode_progress(p, it["out"]))
            self.items.append(it)
            added.append(it)
            self.s["last_dir"] = os.path.dirname(p)
        for it in added:
            self._qrow(it, new=True)
            if it["state"] != "missing":
                self._want_len(it["path"])
            if it["state"] == "wait":
                self.queue_analysis(it["path"])
        self._save_queue()
        if added and select and (self.path is None or len(added) == len(self.items)):
            self.switch_to(added[0]["path"])
        elif added:
            self.status(f"영상 {len(added)}개를 목록에 추가했습니다. 뒤에서 차례로 분석합니다.")

    def _want_len(self, path):
        """길이·형식 읽기 예약. 수백 개를 넣어도 하나씩만 읽음 (한꺼번에 띄우면 메모리·하드가 못 버팀)"""
        with self.aw_lock:
            self.pl_queue.append(path)
            if self.pl_running:
                return
            self.pl_running = True
        threading.Thread(target=self._len_loop, daemon=True).start()

    def _len_loop(self):
        while True:
            with self.aw_lock:
                if not self.pl_queue:
                    self.pl_running = False
                    return
                path = self.pl_queue.pop(0)
            if self._item(path):
                self._probe_len(path)

    def _recheck_missing(self):
        """빠져 있던 드라이브가 다시 연결되면 그 영상들을 되살림"""
        back = [it for it in self.items if it["state"] == "missing" and os.path.isfile(it["path"])]
        for it in back:
            self._revive(it)
        if back:
            self._save_queue()
            self.status(f"다시 연결된 영상 {len(back)}개를 목록에서 쓸 수 있습니다.")
        self.root.after(8000, self._recheck_missing)

    def _revive(self, it):
        x = it.pop("saved", None) or {}
        it["state"] = "done" if x.get("done") else "paused" if x.get("state") == "paused" else \
            "ready" if self._cached(it["path"]) else "wait"
        it["pct"] = x.get("pct", 0.0)
        self._qrow(it)
        self._want_len(it["path"])
        if it["state"] == "wait" and not self.exporting:
            self.queue_analysis(it["path"])

    def _probe_len(self, path):
        try:
            info = fftools.probe(path)
            self.post("item", path, {"dur": info["duration"], "fmt": format_label(info)})
        except Exception:
            self.post("item", path, {"fmt": "읽을 수 없음"})

    def _qrow(self, it, new=False):
        if not new and not self.qtree.exists(it["path"]):
            return
        st = it["state"]
        if st == "wait":
            txt = "분석 대기"
        elif st == "analyzing":
            txt = f"분석 {int(it.get('pct', 0) * 100)}%"
        elif st == "ready":
            txt = "확인함" if it.get("reviewed") else "미확인"
        elif st == "exporting":
            txt = f"내보내는 중 {int(it.get('pct', 0) * 100)}%"
        elif st == "done":
            txt = "완료"
        elif st == "paused":
            txt = f"멈춤 {int(it.get('pct', 0) * 100)}%"
        elif st == "missing":
            txt = "파일 없음"
        else:
            txt = "오류"
        tag = {"done": "done", "error": "err", "missing": "err", "analyzing": "busy", "exporting": "busy",
               "paused": "new"}.get(st, "new" if txt == "미확인" else "")
        self.qtree.put(it["path"], name=os.path.basename(it["path"]), on=it["include"], cur=it["path"] == self.path,
                       state=txt, tag=tag, pct=it.get("pct", 0) if tag == "busy" else 0, info=it.get("fmt", ""),
                       len=fftools.fmt_time(it["dur"]) if it.get("dur") else "")
        if not self.cnt_due:            # 개수 표시는 몰아서 한 번만 (수백 개일 때 느려지지 않게)
            self.cnt_due = True
            self.root.after(60, self._count_row)

    def _count_row(self):
        self.cnt_due = False
        n_on = sum(1 for x in self.items if x["include"])
        self.q_lbl.config(text=f"{n_on}/{len(self.items)}개 체크" if self.items else "")
        self._update_export_btn()

    def _qtree_check(self, path):
        """체크 = 내보낼 영상"""
        it = self._item(path)
        if it:
            it["include"] = not it["include"]
            self._qrow(it)
            self._save_queue()

    def _qtree_sel(self, _e=None):
        sel = self.qtree.selection()
        if len(sel) == 1 and sel[0] != self.path:
            self.switch_to(sel[0])

    def remove_item(self, paths=None):
        """선택한 영상(여러 개 가능)을 목록에서 뺌 — 파일은 지우지 않음"""
        paths = list(paths if paths is not None else self.qtree.selection())
        idx = None
        cur_gone = False
        n = 0
        for path in paths:
            it = self._item(path)
            if not it or it["state"] == "exporting":
                continue
            if idx is None:
                idx = self.items.index(it)
            self.items.remove(it)
            n += 1
            with self.aw_lock:
                if path in self.aw_queue:
                    self.aw_queue.remove(path)
            if self.aw_current == path and self.aw_job:
                self.aw_job.cancel()
            if self.qtree.exists(path):
                self.qtree.delete(path)
            if path == self.path:
                cur_gone = True
        if not n:
            return
        self._save_queue()
        self.status(f"목록에서 {n}개를 뺐습니다. (파일은 그대로 있습니다)")
        if cur_gone:
            if self.items:
                self.switch_to(self.items[min(idx or 0, len(self.items) - 1)]["path"])
            else:
                self._clear_editor()
        for x in self.items:
            self._qrow(x)

    def clear_all(self):
        paths = [x["path"] for x in self.items if x["state"] != "exporting"]
        if not paths:
            return
        if not messagebox.askyesno(APP_NAME, f"목록의 영상 {len(paths)}개를 모두 뺄까요?\n(파일은 지우지 않습니다)"):
            return
        self.remove_item(paths)

    def clear_done(self):
        self.remove_item([x["path"] for x in self.items if x["state"] == "done"])
        self._save_queue()
        for x in self.items:
            self._qrow(x)

    def _save_queue(self):
        q = []
        for it in self.items:
            st = it["state"]
            if st == "missing":             # 드라이브가 빠져 있어도 목록·진행 상태는 그대로 보관
                q.append(dict(it.get("saved") or {}, path=it["path"], include=it["include"]))
                continue
            if st == "exporting":
                st = "paused"
            q.append({"path": it["path"], "include": it["include"], "reviewed": it.get("reviewed", False),
                      "done": st == "done", "state": st if st in ("done", "paused") else "",
                      "pct": it.get("pct", 0.0) if st == "paused" else 0.0, "out": it.get("out", "")})
        self.s["queue"] = q
        self.s["current"] = self.path
        self._save_settings_only()

    def _restore_queue(self):
        q = [x for x in self.s.get("queue", []) if x.get("path")]
        if not q:
            return
        cur = self.s.get("current")
        saved = {os.path.normpath(os.path.abspath(x["path"])): x for x in q}
        self.add_files(list(saved), select=False, saved=saved)
        target = self._item(os.path.normpath(cur)) if cur else None
        if not target or target["state"] == "missing":
            target = next((it for it in self.items if it["state"] != "missing"), None)
        lost = sum(1 for it in self.items if it["state"] == "missing")
        if lost:
            self.root.after(1500, lambda: self.status(
                f"지금 찾을 수 없는 영상 {lost}개는 목록에 남겨 두었습니다. 드라이브를 연결하면 자동으로 살아납니다."))
        if target:
            self.switch_to(target["path"])
        n = sum(1 for it in self.items if it["state"] == "paused")
        if n:
            self.root.after(1500, lambda: self.status(
                f"지난번에 멈춘 내보내기가 {n}개 있습니다. 오른쪽 위 '이어서 내보내기'를 누르면 멈춘 곳부터 계속합니다."))

    def _clear_editor(self):
        self.pause()
        self.path = self.info = self.analysis = self.crop = None
        self.segs, self.sel, self.t = [], None, 0.0
        self.last_img = None
        self.pv.itemconfig(self.pv_img, image="")
        self.pv.itemconfig(self.pv_msg, state="normal")
        for it in (self.pv_badge_bg, self.pv_badge, self.pv_frame):
            self.pv.itemconfig(it, state="hidden")
        self.file_lbl.config(text="")
        self.file_sub.config(text="")
        self.crop_draw = False
        self.cropbar.place_forget()
        self._crop_refresh()
        self._undo_reset()
        self.sum_lbl.config(text="")
        self.refresh()
        self._update_time()

    # ════════════════ 분석 (백그라운드 + 지금 보는 영상) ════════════════
    def queue_analysis(self, path):
        with self.aw_lock:
            if path in self.aw_queue or path == self.aw_current:
                return
            self.aw_queue.append(path)
            if self.aw_thread is None:
                self.aw_thread = threading.Thread(target=self._aw_loop, daemon=True)
                self.aw_thread.start()

    def _aw_loop(self):
        while True:
            with self.aw_lock:
                if not self.aw_queue:
                    self.aw_current = None
                    self.aw_thread = None       # 같은 잠금 안에서 끝냄 → 새로 넣은 영상이 묻히지 않음
                    return
                path = self.aw_queue.pop(0)
                self.aw_current = path
                self.aw_job = fftools.Job()
                job = self.aw_job
            if path != self.fg_path:
                self._analyze_work(path, job, foreground=False)
            with self.aw_lock:
                self.aw_current = None

    def _analyze_work(self, path, job, foreground, use_cache=True, keep_saved=True):
        try:
            if job.cancelled:
                raise RuntimeError("취소됨")
            info = fftools.probe(path)
            if foreground:
                self.post("probed", path, info)
            a = analyzer.analyze(path, info, dict(self.s), progress=lambda r, msg: self.post("aprog", path, r, msg),
                                 job=job, use_cache=use_cache)
            it = self._item(path)
            # 내보내다 멈춘 영상은 구간이 바뀌면 처음부터 다시 해야 하므로 그대로 둠
            segs, restored, added = load_or_detect(path, a, info, self.s, keep_saved,
                                                   upgrade=not (it and it["state"] == "paused"), job=job,
                                                   progress=lambda r, msg: self.post("aprog", path, r, msg))
            if restored and added:
                restored = added
            self.post("analyzed", path, info, a, segs, restored)
        except Exception as e:
            if not job.cancelled:
                errlog.write("분석", str(e) or type(e).__name__, path=path, exc=e)
            self.post("afail", path, "취소됨" if job.cancelled else str(e))

    def switch_to(self, path, use_cache=True, keep_saved=True):
        """목록의 영상을 편집 화면에 띄움"""
        it = self._item(path)
        if not it:
            return
        if it["state"] == "missing":
            if not os.path.isfile(path):
                self.status("파일을 찾을 수 없습니다. 외장·네트워크 드라이브가 연결돼 있는지 확인해주세요: " + path)
                return
            self._revive(it)
        self.pause()
        self._save_state()
        old = self.path
        self.path = path
        self.info = None
        self.analysis = None
        self.crop = None
        self.segs = []
        self.sel = None
        self.t = 0.0
        self.last_img = None
        self.refresh()
        self.sum_lbl.config(text="분석 중...")
        self.file_lbl.config(text=os.path.basename(path))
        self.file_sub.config(text="")
        self.crop_draw = False
        self.pv_drag = None
        self.csel = None
        self.cropbar.place_forget()
        self._crop_refresh()
        self._undo_reset()
        if self.qtree.selection() != (path,):
            self.qtree.selection_set(path)
        self.qtree.see(path)
        for x in self.items:
            if x["path"] in (old, path):
                self._qrow(x)
        self.s["current"] = path
        # 이미 백그라운드에서 분석 중이면 그 결과를 기다림, 아니면 바로 따로 분석
        with self.aw_lock:
            if path in self.aw_queue:
                self.aw_queue.remove(path)
            waiting = path == self.aw_current and use_cache
        if self.fg_job:
            self.fg_job.cancel()
        threading.Thread(target=self._probe_only, args=(path,), daemon=True).start()
        if waiting:
            self.status("뒤에서 분석 중인 영상입니다. 끝나면 바로 보여드립니다.")
            return
        self.fg_path = path
        self.fg_job = fftools.Job()
        self.cancel_btn.config(state="normal")
        job = self.fg_job

        def work():
            if not self._cached(path):
                time.sleep(0.3)         # 빠르게 넘기는 중이면 분석을 시작하지 않음
            self._analyze_work(path, job, foreground=False, use_cache=use_cache, keep_saved=keep_saved)
            if self.fg_job is job:
                self.fg_job = None
                self.fg_path = None

        threading.Thread(target=work, daemon=True).start()

    def _probe_only(self, path):
        time.sleep(0.12)
        if path != self.path:           # 빠르게 넘기는 중이면 읽지 않음
            return
        try:
            self.post("probed", path, fftools.probe(path))
        except Exception as e:
            errlog.write("영상 정보 읽기", str(e) or type(e).__name__, path=path, exc=e)
            self.post("afail", path, str(e))

    def _on_probed(self, path, info):
        """분석 전이라도 바로 재생·탐색 가능"""
        if path != self.path or self.info is not None:
            return
        self.info = info
        self.view = (0.0, info["duration"])
        codec = info["vcodec"].upper() + (" 10bit" if info.get("ten_bit") else "")
        self.file_sub.config(text=f"{codec}  ·  {info['width']}x{info['height']}  ·  {info.get('fps', 0):.0f}fps")
        self.pv.itemconfig(self.pv_msg, state="hidden")
        self.draw_timeline()
        self.show_at(0.0)

    def _on_analyzed(self, path, info, a, segs, restored):
        it = self._item(path)
        if it:
            if it["state"] not in ("exporting", "done", "paused"):
                it["state"] = "ready"
            it["dur"] = info["duration"]
        if path != self.path:
            if it:
                self._qrow(it)
            return
        if not self.exporting and not self.fg_job:
            self.cancel_btn.config(state="disabled")
        if self.info is None:
            self._on_probed(path, info)
        self.info, self.analysis, self.segs = info, a, segs
        self.crop = self.csel = None
        self._undo_reset()
        self._load_crop(path, info, a)
        if it:
            it["reviewed"] = True
            self._qrow(it)
            self._save_queue()
        self.prog.config(value=1000)
        self.refresh()
        if self.segs:
            self.select(0)
        nsus = sum(1 for g in self.segs if g.get("kind") == "blur2" and not g.get("cut"))
        msg = (f"이전에 확인하던 내용에서 티켓방·알림창 가림 {restored}곳을 새로 더하거나 바로잡았습니다. 타임라인에서 확인하세요."
               if restored is not True and restored else
               "이전에 확인하던 내용을 불러왔습니다. (새로 찾으려면 '다시 찾기')") if restored else \
            f"분석 완료 — 잘라낼 구간 {sum(1 for g in self.segs if g.get('cut'))}개" + (
                f", 흐림 의심 {nsus}개(확인 후 X 키로 자르기)" if nsus else "") + ". 타임라인에서 확인하고 경계를 끌어 조절하세요."
        self.status(msg)

    def redetect(self):
        if not self.path or self.analysis is None:
            return
        if any(not s.get("auto", True) for s in self.segs) or any(bool(s.get("cut")) == (s.get("kind") == "blur2") for s in self.segs):
            if not messagebox.askyesno(APP_NAME, "직접 고친 내용이 사라지고 설정 기준으로 다시 찾습니다. 계속할까요?"):
                return
        base = analyzer.cache_path(self.path, int(self.analysis.fps))[:-4]
        look = any(self.s.get(k, True) and not os.path.isfile(base + f)
                   for k, f in (("shade_on", SHADE_FILE), ("ticket_on", TICKET_FILE)))
        if int(self.analysis.fps) != int(self.s.get("analysis_fps", 5)) or look:    # 뒤에서 찾아야 하는 경우
            self.switch_to(self.path, use_cache=True, keep_saved=False)
            return
        self.segs = analyzer.detect(self.analysis, self.info["duration"], self.s, tickets=ticket_times(
            self.path, self.analysis, self.info, self.s, only_saved=True))
        shade.add(self.segs, shade_runs(self.path, self.analysis, self.info, self.s, only_saved=True))
        self.sel = None
        self._save_state()
        self.refresh()
        if self.segs:
            self.select(0)
        self.status(f"다시 찾았습니다 — 잘라낼 구간 {len(self.segs)}개")

    # ════════════════ 프리뷰 ════════════════
    def _pv_size(self):
        """프리뷰 디코딩 크기 (화질 선택 반영, 짝수)"""
        f = dict(PREVIEW_Q).get(self.pq_var.get(), 0.5)
        # 세로로 돌려 찍은 영상(회전 정보)도 찌그러지지 않게 '보이는' 크기 기준
        w = max(2, int((self.info.get("disp_w") or self.info["width"]) * f)) // 2 * 2
        h = max(2, int((self.info.get("disp_h") or self.info["height"]) * f)) // 2 * 2
        return w, h

    def _layout_preview(self):
        w, h = self.pv.winfo_width(), self.pv.winfo_height()
        self.pv.coords(self.pv_img, w / 2, h / 2)
        self.pv.coords(self.pv_msg, w / 2, h / 2)
        if self.last_img is not None:
            self._render(self.last_img, self.t)

    def cut_at(self, t):
        for s in self.segs:
            if s.get("cut") and s["start"] <= t < s["end"]:
                return s
        return None

    def _render(self, img, t):
        self.last_img = img
        rect = self._draw_rect() if self.crop_draw else self._crop_rect(t)
        if rect and self.crop and not self.crop_draw:
            # 저장될 모습: 잘라낸 부분을 크기 그대로 가운데, 나머지 검은색
            fx, fy = img.size[0] / self.crop["W"], img.size[1] / self.crop["H"]
            x, y, w, h = rect
            box = (int(x * fx), int(y * fy), int((x + w) * fx), int((y + h) * fy))
            part = img.crop(box)
            canvas = Image.new("RGB", img.size, (0, 0, 0))
            canvas.paste(part, ((img.size[0] - part.size[0]) // 2, (img.size[1] - part.size[1]) // 2))
            img = canvas
        cw, ch = max(2, self.pv.winfo_width()), max(2, self.pv.winfo_height())
        iw, ih = img.size
        sc = min(cw / iw, ch / ih)
        dw, dh = max(2, int(iw * sc)), max(2, int(ih * sc))
        im = img.resize((dw, dh), Image.BILINEAR) if (dw, dh) != (iw, ih) else img
        seg = self.cut_at(t) if self.dark_var.get() and not self.crop_draw else None
        if seg is not None:
            im = ImageEnhance.Brightness(im).enhance(0.32)
        if self.crop_draw and rect:              # 남길 영역만 밝게
            W0, H0 = self._crop_wh()
            bx = (int(rect[0] / W0 * dw), int(rect[1] / H0 * dh), int((rect[0] + rect[2]) / W0 * dw),
                  int((rect[1] + rect[3]) / H0 * dh))
            keep = im.crop(bx)
            im = ImageEnhance.Brightness(im).enhance(0.35)
            im.paste(keep, bx[:2])
        if self.photo is not None and (self.photo.width(), self.photo.height()) == (dw, dh):
            self.photo.paste(im)
        else:
            self.photo = ImageTk.PhotoImage(im)
            self.pv.itemconfig(self.pv_img, image=self.photo)
        x0, y0 = (cw - dw) / 2, (ch - dh) / 2
        self.pv_geom = (x0, y0, dw, dh)
        self.pv.delete("cropui")
        if self.crop_draw and rect:
            self._draw_handles(rect)
        st = "normal" if seg is not None else "hidden"
        if seg is not None:
            txt = f"  ✂ 잘릴 구간 · {analyzer.KINDS.get(seg['kind'], seg['kind'])}  "
            self.pv.itemconfig(self.pv_badge, text=txt)
            self.pv.coords(self.pv_badge, x0 + 14, y0 + 14)
            bb = self.pv.bbox(self.pv_badge)
            if bb:
                self.pv.coords(self.pv_badge_bg, bb[0] - 2, bb[1] - 4, bb[2] + 2, bb[3] + 4)
            self.pv.coords(self.pv_frame, x0 + 1, y0 + 1, x0 + dw - 2, y0 + dh - 2)
        for it in (self.pv_badge_bg, self.pv_badge, self.pv_frame):
            self.pv.itemconfig(it, state=st)
        self.pv.tag_raise(self.pv_badge_bg)
        self.pv.tag_raise(self.pv_badge)

    # ════════════════ 크롭 직접 지정 ════════════════
    def _crop_wh(self):
        if self.crop:
            return self.crop["W"], self.crop["H"]
        return self.info.get("disp_w") or self.info["width"], self.info.get("disp_h") or self.info["height"]

    def _real(self, sg):
        """크롭 줄에 보일 구간인지 (자동으로 '전체 화면'이라 판단한 곳은 숨김, 직접 만든 것은 보임)"""
        return bool(sg.get("manual")) or not layout._is_full(sg["rect"], self.crop["W"], self.crop["H"])

    def _crop_vis(self):
        return [g for g in self._crop_segs() if self._real(g)]

    def _crop_at(self, t):
        return next((g for g in self._crop_vis() if g["start"] <= t < g["end"]), None)

    def _draw_rect(self):
        """그리는 중인 영역 (없으면 화면 전체)"""
        if self.pv_drag and self.pv_drag.get("rect"):
            return self.pv_drag["rect"]
        g = self._crop_at(self.t) if self.crop else None
        W0, H0 = self._crop_wh()
        return list(g["rect"]) if g else [0, 0, W0 // 2 * 2, H0 // 2 * 2]

    def toggle_crop_draw(self):
        if not self.info or self.analysis is None:
            messagebox.showinfo(APP_NAME, "영상 분석이 끝난 뒤 지정할 수 있습니다.")
            return
        self.pause()
        self.crop_draw = not self.crop_draw
        self.pv_drag = None
        self.crop_btn.config(style="On.TButton" if self.crop_draw else "Flat.TButton",
                             image=ui.icon("crop", ACCENT if self.crop_draw else TEXT))
        t = self.t
        if self.crop_draw:
            if self.crop is None:
                W0, H0 = self._crop_wh()
                self.crop = {"W": W0, "H": H0, "segs": []}
            g = self.csel
            if g is not None and not g["start"] <= t < g["end"] and self._crop_at(t) is None:
                t = g["start"]
            self.show_side("crop")
            self._crop_pick(self._crop_at(t), move=False)
            self.cropbar.place(relx=0.5, y=ui.px(10), anchor="n")
            self._cropbar_text()
            self.status("프리뷰에서 테두리를 끌어 맞추거나 새로 그리세요. 밝은 부분만 남고 나머지는 검은색이 됩니다. (끝나면 Enter)")
        else:
            self.cropbar.place_forget()
            self.pv.config(cursor="arrow")
        self.show_at(t)
        if self.last_img is not None:
            self._render(self.last_img, t)

    def _cropbar_text(self):
        g = self._crop_at(self.t)
        x, y, w, h = self._draw_rect()
        if g is not None:
            k = self._crop_vis().index(g) + 1
            txt = f"크롭 {k}   {fftools.fmt_time(g['start'])} ~ {fftools.fmt_time(g['end'])}   ·   {w}x{h}"
        else:
            txt = "남길 영역을 끌어 그리세요"
        if self.cropbar_lbl.cget("text") != txt:
            self.cropbar_lbl.config(text=txt)

    def _draw_handles(self, rect):
        x0, y0, dw, dh = self.pv_geom
        W0, H0 = self._crop_wh()
        a, b = x0 + rect[0] / W0 * dw, y0 + rect[1] / H0 * dh
        c, d = x0 + (rect[0] + rect[2]) / W0 * dw, y0 + (rect[1] + rect[3]) / H0 * dh
        cv, r = self.pv, ui.px(5)
        cv.create_rectangle(a, b, c, d, outline=ACCENT, width=2, tags="cropui")
        for k in (1, 2):
            cv.create_line(a + (c - a) * k / 3, b, a + (c - a) * k / 3, d, fill="#7d8894", dash=(2, 4), tags="cropui")
            cv.create_line(a, b + (d - b) * k / 3, c, b + (d - b) * k / 3, fill="#7d8894", dash=(2, 4), tags="cropui")
        for hx, hy in ((a, b), ((a + c) / 2, b), (c, b), (a, (b + d) / 2), (c, (b + d) / 2), (a, d), ((a + c) / 2, d), (c, d)):
            cv.create_rectangle(hx - r, hy - r, hx + r, hy + r, fill="white", outline=ui.INK, tags="cropui")
        self._cropbar_text()

    def _pv_xy(self, e):
        """마우스 위치 → 원본 화소 위치"""
        x0, y0, dw, dh = self.pv_geom
        W0, H0 = self._crop_wh()
        return min(max(0.0, (e.x - x0) / dw * W0), W0), min(max(0.0, (e.y - y0) / dh * H0), H0)

    def _pv_part(self, e):
        """마우스가 크롭 테두리의 어디인지: 'nw' 'e' … / 'in' / 'new'"""
        x, y, w, h = self._draw_rect()
        W0, H0 = self._crop_wh()
        mx, my = self._pv_xy(e)
        tol = ui.px(9) * W0 / max(1, self.pv_geom[2])
        near_x, near_y = x - tol <= mx <= x + w + tol, y - tol <= my <= y + h + tol
        p = ""
        if near_x and near_y:
            p += "n" if abs(my - y) <= tol else "s" if abs(my - y - h) <= tol else ""
            p += "w" if abs(mx - x) <= tol else "e" if abs(mx - x - w) <= tol else ""
        if p:
            return p
        if x < mx < x + w and y < my < y + h and not layout._is_full([x, y, w, h], W0, H0):
            return "in"
        return "new"

    CURSORS = {"n": "sb_v_double_arrow", "s": "sb_v_double_arrow", "w": "sb_h_double_arrow", "e": "sb_h_double_arrow",
               "nw": "top_left_corner", "ne": "top_right_corner", "sw": "bottom_left_corner", "se": "bottom_right_corner",
               "in": "fleur", "new": "crosshair"}

    def _pv_hover(self, e):
        if self.crop_draw and self.pv_geom and not self.pv_drag:
            self.pv.config(cursor=self.CURSORS[self._pv_part(e)])

    def _pv_press(self, e):
        if not self.crop_draw:
            self.toggle_play()
            return
        if self.pv_geom:
            self.pv_drag = {"part": self._pv_part(e), "at": self._pv_xy(e), "r0": self._draw_rect(), "rect": None}

    def _pv_motion(self, e):
        d = self.pv_drag
        if not (self.crop_draw and d and self.pv_geom):
            return
        W0, H0 = self._crop_wh()
        (ax, ay), (mx, my), (x, y, w, h), p = d["at"], self._pv_xy(e), d["r0"], d["part"]
        if p == "new":
            a, b, c, f = min(ax, mx), min(ay, my), max(ax, mx), max(ay, my)
        elif p == "in":
            a, b = min(max(0, x + mx - ax), W0 - w), min(max(0, y + my - ay), H0 - h)
            c, f = a + w, b + h
        else:
            a, b, c, f = x, y, x + w, y + h
            if "w" in p:
                a = min(mx, c - 32)
            if "e" in p:
                c = max(mx, a + 32)
            if "n" in p:
                b = min(my, f - 32)
            if "s" in p:
                f = max(my, b + 32)
        a, b = int(max(0, a)) // 2 * 2, int(max(0, b)) // 2 * 2
        d["rect"] = [a, b, (min(W0, int(round(c))) - a) // 2 * 2, (min(H0, int(round(f))) - b) // 2 * 2]
        if self.last_img is not None:
            self._render(self.last_img, self.t)

    def _pv_release(self, e):
        d, self.pv_drag = self.pv_drag, None
        if not (self.crop_draw and d and d["rect"]):
            return
        if d["rect"][2] < 32 or d["rect"][3] < 32:
            self.status("영역이 너무 작습니다. 다시 그려주세요.")
        else:
            self._crop_apply(d["rect"])
        if self.last_img is not None:
            self._render(self.last_img, self.t)

    def _crop_apply(self, rect):
        """그린 영역을 지금 위치의 크롭 구간에 적용 (구간이 없으면 만듦)"""
        g = self._crop_at(self.t)
        if g is None:
            vis = self._crop_vis()
            a = max([x["end"] for x in vis if x["end"] <= self.t] + [0.0])
            b = min([x["start"] for x in vis if x["start"] > self.t] + [self._dur()])
            g = self._crop_insert(a, b, rect)
        g.update({"rect": list(rect), "on": True, "manual": True})
        self.csel = g
        self._crop_on()
        self._save_crop()
        self.draw_timeline()
        self.status(f"{fftools.fmt_time(g['start'])} ~ {fftools.fmt_time(g['end'])} 구간의 크롭을 {rect[2]}x{rect[3]} 로 맞췄습니다.")

    def _crop_on(self):
        if not self.crop_var.get():
            self.crop_var.set(True)
            self.s["auto_crop"] = True
            self._save_settings_only()

    def _crop_insert(self, a, b, rect=None):
        """a~b 에 새 크롭 구간. 이미 있던 구간은 겹치는 만큼 비켜남 (가운데에 넣으면 앞뒤 둘로 나뉨)"""
        a, b = round(a, 2), round(b, 2)
        W0, H0 = self.crop["W"], self.crop["H"]
        if rect is None:
            near = self._crop_at(a) or self._crop_at((a + b) / 2)
            rect = near["rect"] if near else [0, 0, W0 // 2 * 2, H0 // 2 * 2]
        out = []
        for g in self._crop_segs():
            if g["end"] <= a or g["start"] >= b:
                out.append(g)
                continue
            for x, y in ((g["start"], a), (b, g["end"])):
                if y - x >= 0.3:
                    out.append({**g, "rect": list(g["rect"]), "start": x, "end": y})
        new = {"start": a, "end": b, "rect": list(rect), "on": True, "manual": True}
        self.crop["segs"] = out + [new]
        self.crop["segs"].sort(key=lambda g: g["start"])
        return new

    def _crop_whole(self):
        """지금 영역을 영상 전체에"""
        rect = self._draw_rect()
        self.crop["segs"] = [{"start": 0.0, "end": self._dur(), "rect": rect, "on": True, "manual": True}]
        self.csel = self.crop["segs"][0]
        self._crop_on()
        self._save_crop()
        self.draw_timeline()
        self.show_at(self.t)
        self.status("이 영역을 영상 전체에 적용했습니다. (되돌리기: Ctrl+Z)")

    # ── 크롭 구간 목록 ──
    def _crop_refresh(self):
        self._ct_busy = True
        t = self.ctree
        t.delete(*t.get_children())
        vis = self._crop_vis() if self.crop else []
        if self.csel is not None and not any(g is self.csel for g in vis):
            self.csel = next((g for g in vis if g["start"] <= self.csel["start"] < g["end"]), None)
        for i, g in enumerate(vis):
            on = g.get("on", True) and self.crop_var.get()
            full = layout._is_full(g["rect"], self.crop["W"], self.crop["H"])
            t.insert("", "end", iid=str(i), text=f"  크롭 {i + 1}", image=ui.chip(CROP_COLS[i % len(CROP_COLS)], dash=not on),
                     tags=() if on else ("off",), values=(
                         fftools.fmt_time(g["start"]), fftools.fmt_time(g["end"]),
                         "전체 화면" if full else f"{g['rect'][2]}x{g['rect'][3]}", "켬" if on else "끔"))
            if g is self.csel:
                t.selection_set(str(i))
                t.see(str(i))
        self.crop_lbl.config(text="영상을 열면 자동으로 찾습니다." if not self.crop else
                             f"{len(vis)}개  ·  구간마다 남길 영역을 다르게 둘 수 있습니다." if vis else
                             "크롭 없음  ·  '구간 추가'나 '영역 그리기'로 만드세요.")
        self.root.after_idle(lambda: setattr(self, "_ct_busy", False))

    def _ctree_sel(self, _e=None):
        sel = self.ctree.selection()
        vis = self._crop_vis() if self.crop else []
        if getattr(self, "_ct_busy", False) or not sel or int(sel[0]) >= len(vis):
            return
        self._crop_pick(vis[int(sel[0])])

    def _crop_pick(self, g, move=True):
        self.csel = g
        if g is not None:
            self.last_kind = "crop"
            for i, x in enumerate(self._crop_vis()):
                if x is g and self.ctree.selection() != (str(i),):
                    self.ctree.selection_set(str(i))
                    self.ctree.see(str(i))
            if move and not g["start"] <= self.t < g["end"]:
                self.pause()
                self.show_at(g["start"])
            v0, v1 = self.view
            if g["end"] < v0 or g["start"] > v1:
                self._set_view(g["start"] - (v1 - v0) * 0.1, g["start"] + (v1 - v0) * 0.9)
        self.draw_timeline()

    def _crop_need(self):
        if not self.info or self.analysis is None or self.crop is None:
            self.status("영상 분석이 끝난 뒤 할 수 있습니다.")
            return False
        return True

    def _crop_target(self):
        """버튼이 손댈 구간: 고른 것, 없으면 빨간 선이 있는 곳"""
        g = self.csel if self.csel is not None else self._crop_at(self.t)
        if g is None:
            self.status("먼저 크롭 구간을 고르세요. (없으면 '구간 추가')")
        return g

    def crop_add_here(self):
        if not self._crop_need():
            return
        t = min(self.t, self._dur())
        cur = self._crop_at(t)
        lim = cur["end"] if cur else min([g["start"] for g in self._crop_vis() if g["start"] > t] + [self._dur()])
        if lim - t < 0.5:
            self.status("이 위치에는 새 구간을 만들 자리가 부족합니다. 조금 앞으로 옮겨주세요.")
            return
        v0, v1 = self.view
        self._crop_make(t, min(lim, t + max(5.0, (v1 - v0) * 0.15)))

    def _crop_make(self, a, b):
        g = self._crop_insert(a, b)
        self.csel = g
        self._crop_on()
        self._save_crop()
        self.show_side("crop")
        self.t = g["start"]
        if not self.crop_draw:
            self.toggle_crop_draw()
        else:
            self._crop_pick(g, move=False)
            self.show_at(self.t)
        self.status("새 크롭 구간을 만들었습니다. 프리뷰에서 영역을 맞추고, 길이는 타임라인 크롭 줄의 양 끝을 끌어 조절하세요.")

    def crop_split_here(self):
        if self._crop_need():
            g = self._crop_at(self.t)
            if g is None:
                self.status("빨간 선을 나눌 크롭 구간 위에 놓아주세요.")
            else:
                self._crop_split(g, self.t)

    def crop_toggle_sel(self):
        g = self._crop_need() and self._crop_target()
        if g:
            self._crop_toggle(g)

    def crop_delete_sel(self):
        g = self._crop_need() and self._crop_target()
        if g:
            self._crop_delete(g)

    def crop_all_off(self):
        if not self.crop or not self.crop.get("segs"):
            self.status("켜진 크롭이 없습니다.")
            return
        for sg in self.crop["segs"]:
            sg["on"] = False
        self._save_crop()
        self.draw_timeline()
        self.show_at(self.t)
        self.status("이 영상의 크롭을 모두 껐습니다. (오른쪽 '크롭 구간'에서 하나씩 다시 켤 수 있습니다)")

    def _display_loop(self):
        seq0, d = self.shown_seq, None
        try:
            d = self.slot.get()
            if d and d[0] != self.shown_seq:
                seq, img, t, kind = d
                self.shown_seq = seq
                if kind == "play" and self.player.playing:
                    self.t = t
                    self._render(img, t)
                    self.frames_shown += 1
                    self._after_play_frame(t)
                elif kind != "play" and not self.player.playing:
                    self._render(img, t)
                    self.frames_shown += 1
            self._play_icon(self.player.playing)
        except Exception as e:
            errlog.write("프리뷰", f"{type(e).__name__}: {e}", path=self.path, exc=e)
            self.status(f"프리뷰 오류: {e}")
        busy = self.player.playing or self.drag or self.pv_drag or d and d[0] != seq0
        self.root.after(15 if busy else 40, self._display_loop)      # 가만히 있을 때는 덜 자주 확인

    def _after_play_frame(self, t):
        self._update_time()
        self._move_playhead()
        v0, v1 = self.view
        span = v1 - v0
        if t > v1 - span * 0.03 or t < v0:
            self._set_view(t - span * 0.1, t - span * 0.1 + span)
        if self.skip_var.get():
            seg = self.cut_at(t + 0.05)
            if seg is not None:
                if seg["end"] >= self._dur() - 0.1:
                    self.pause()
                else:
                    self.play(seg["end"] + 0.01)

    def show_at(self, t, fast=False):
        """멈춘 상태에서 t 지점 보여주기 (끄는 중엔 썸네일 먼저)"""
        if not self.info:
            return
        self.t = min(max(0.0, t), self._dur())
        self._update_time()
        self._move_playhead()
        if fast and self.analysis is not None:
            th = self.analysis.thumb(self.t)
            if th is not None:
                self._render(Image.fromarray(th), self.t)
        self.scrub.request(self.path, self.t, self._pv_size())

    def _update_time(self):
        self.time_lbl.config(text=f"{fftools.fmt_time(self.t, True)} / {fftools.fmt_time(self._dur())}")

    def play(self, t=None):
        if not self.info:
            return
        if self.crop_draw:
            self.toggle_crop_draw()
        t = self.t if t is None else t
        if t >= self._dur() - 0.2:
            t = 0.0
        self.scrub.cancel()
        self.t = t
        sp = dict(SPEEDS).get(self.speed_var.get(), 1.0)
        self.player.start(self.path, self.info, t, self._pv_size(), speed=sp, sound=self.sound_var.get(),
                          use_gpu=self.s.get("use_gpu", True))
        self._play_icon(True)

    def pause(self):
        if self.player.playing:
            self.player.stop()
        self._play_icon(False)

    def toggle_play(self):
        if self.player.playing:
            self.pause()
        else:
            self.play()

    def step(self, d):
        was = self.player.playing
        self.pause()
        t = self.t + d
        if was:
            self.play(max(0.0, t))
        else:
            self.show_at(t)

    def jump_seg(self, d):
        if not self.segs:
            return
        if self.sel is None:
            i = 0 if d > 0 else len(self.segs) - 1
        else:
            i = min(max(0, self.sel + d), len(self.segs) - 1)
        self.select(i)

    # ════════════════ 키보드 ════════════════
    def _on_key(self, e):
        w = self.root.focus_get()
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Spinbox, ttk.Combobox)) and e.keysym not in ("F5",):
            return
        if w is not None and w.winfo_toplevel() is not self.root:
            return
        ks = e.keysym
        ch = HANGUL_KEYS.get(e.char, e.char.lower() if e.char else "")
        shift, ctrl = bool(e.state & 0x1), bool(e.state & 0x4)
        if ks == "space":
            self.toggle_play()
        elif ks == "Left":
            self.step(-5.0 if shift else -1.0)
        elif ks == "Right":
            self.step(5.0 if shift else 1.0)
        elif ch == ",":
            self.step(-1.0 / max(1.0, self.info["fps"] if self.info else 30))
        elif ch == ".":
            self.step(1.0 / max(1.0, self.info["fps"] if self.info else 30))
        elif ks in ("Up", "Prior") and w is not self.tree:
            self.jump_seg(-1)
        elif ks in ("Down", "Next") and w is not self.tree:
            self.jump_seg(1)
        elif ks == "Home":
            self.step(-self.t)
        elif ks == "End":
            self.step(self._dur() - self.t - 0.1)
        elif ks == "Delete":
            if self.last_kind == "crop" and self.csel is not None:
                self.crop_delete_sel()
            else:
                self.delete_seg()
        elif ctrl and ch in ("z", "\x1a") or ctrl and ks.lower() == "z":
            self.redo() if shift else self.undo()
        elif ctrl and ks.lower() == "y":
            self.redo()
        elif ctrl:
            return
        elif ks in ("Return", "Escape") and self.crop_draw:
            self.toggle_crop_draw()
        elif ch == "c":
            self.toggle_crop_draw()
        elif ch == "x":
            self.toggle()
        elif ch == "i":
            self.set_edge_here("start")
        elif ch == "o":
            self.set_edge_here("end")
        elif ch == "a":
            self.add_here()
        else:
            return
        return "break"

    # ════════════════ 목록·선택 ════════════════
    def refresh(self):
        self.segs.sort(key=lambda s: (s["start"], s["end"]))
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(self.segs):
            cut = bool(s.get("cut"))
            self.tree.insert("", "end", iid=str(i), tags=() if cut else ("keep",), text="  " + analyzer.KINDS.get(s["kind"], s["kind"]),
                             image=ui.chip(analyzer.KIND_COLORS.get(s["kind"], "#999999"), dash=not cut), values=(
                                 fftools.fmt_time(s["start"], True), f"{s['end'] - s['start']:.1f}초",
                                 "자르기" if cut else "살리기"))
        if self.sel is not None and self.sel < len(self.segs):
            self.tree.selection_set(str(self.sel))
            self.tree.see(str(self.sel))
        self._toggle_label()
        self._summary()
        self.draw_timeline()

    def _toggle_label(self):
        """고른 구간에 맞춰 '자르기' ↔ '살리기'"""
        s = self._cur()
        keep = bool(s and s.get("cut"))
        self.toggle_btn.config(text=" 살리기" if keep else " 자르기", image=ui.icon("keep" if keep else "cut"))

    def _summary(self):
        if not self.info or self.analysis is None:
            return
        cuts = [s for s in self.segs if s.get("cut")]
        keep = sum(b - a for a, b in analyzer.keep_ranges(self.segs, self.info["duration"]))
        self.sum_lbl.config(text=f"{len(cuts)}개 · {fftools.fmt_time(self.info['duration'] - keep)} 삭제   →   "
                                 f"결과 {fftools.fmt_time(keep)}  (원본 {fftools.fmt_time(self.info['duration'])})")

    def _tree_sel(self, _e=None):
        sel = self.tree.selection()
        if sel:
            i = int(sel[0])
            if i != self.sel:
                self.select(i, from_tree=True)

    def select(self, i, from_tree=False, move=True):
        if i is None or not (0 <= i < len(self.segs)):
            return
        self.sel = i
        self.last_kind = "cut"
        s = self.segs[i]
        self._toggle_label()
        if not from_tree:
            self.tree.selection_set(str(i))
            self.tree.see(str(i))
        v0, v1 = self.view
        span = v1 - v0
        need = (s["end"] - s["start"]) * 1.6 + 4
        if need > span or s["start"] < v0 or s["end"] > v1:
            span = max(span, need) if need > span else span
            c = (s["start"] + s["end"]) / 2
            self._set_view(c - span / 2, c + span / 2)
        else:
            self.draw_timeline()
        if move:
            self.pause()
            self.show_at(s["start"], fast=True)

    # ════════════════ 편집 ════════════════
    def _cur(self):
        if self.sel is None or self.sel >= len(self.segs):
            return None
        return self.segs[self.sel]

    def toggle(self):
        s = self._cur()
        if not s:
            return
        s["cut"] = not s.get("cut")
        self._changed()
        if self.last_img is not None and not self.player.playing:
            self._render(self.last_img, self.t)

    def delete_seg(self):
        s = self._cur()
        if not s:
            return
        del self.segs[self.sel]
        self.sel = min(self.sel, len(self.segs) - 1) if self.segs else None
        self._changed()

    def set_edge_here(self, which):
        s = self._cur()
        if not s:
            return
        t = round(self.t, 2)
        if which == "start" and t < s["end"] - 0.2:
            s["start"] = t
        elif which == "end" and t > s["start"] + 0.2:
            s["end"] = t
        else:
            self.status("구간의 시작은 끝보다 앞이어야 합니다.")
            return
        s["auto"] = False
        self._changed()

    def add_here(self):
        if not self.info:
            return
        st = round(self.t, 2)
        nxt = min([s["start"] for s in self.segs if s["start"] > st + 0.2] + [self._dur()])
        if self.cut_at(st) is not None:
            self.status("이미 잘릴 구간 안입니다.")
            return
        seg = {"start": st, "end": round(min(nxt, st + 5.0), 2), "kind": "manual", "cut": True, "auto": False}
        if seg["end"] - seg["start"] < 0.2:
            return
        self.segs.append(seg)
        self._changed(seg)
        self.status("구간을 추가했습니다. 타임라인에서 끝 경계를 끌어 길이를 맞추세요.")

    def all_cut(self, v):
        for s in self.segs:
            s["cut"] = v
        self._changed()

    def _changed(self, keep=None):
        cur = keep or self._cur()
        self.segs.sort(key=lambda s: (s["start"], s["end"]))
        if cur in self.segs:
            self.sel = self.segs.index(cur)
        self._save_state()
        self.refresh()
        self._note()

    def _save_state(self):
        if self.path and self.analysis:
            try:
                with open(segs_file(self.path, int(self.analysis.fps)), "w", encoding="utf-8") as f:
                    json.dump(self.segs, f, ensure_ascii=False)
            except Exception:
                pass
        self._save_settings_only()

    def _save_settings_only(self):
        try:
            self.s["out_dir"] = self.dir_var.get().strip()
        except Exception:
            pass
        save_settings(self.s)

    # ════════════════ 타임라인 ════════════════
    def _w(self):
        return max(10, self.tl.winfo_width())

    def _x(self, t):
        v0, v1 = self.view
        return (t - v0) / max(1e-6, v1 - v0) * self._w()

    def _t(self, x):
        v0, v1 = self.view
        return v0 + (v1 - v0) * x / self._w()

    def _set_view(self, a, b):
        d = self._dur()
        span = min(d, max(3.0, b - a))
        a = min(max(0.0, a), max(0.0, d - span))
        self.view = (a, a + span)
        self.draw_timeline()

    def _scroll_view(self, *args):
        d = self._dur()
        v0, v1 = self.view
        span = v1 - v0
        if args[0] == "moveto":
            self._set_view(float(args[1]) * d, float(args[1]) * d + span)
        elif args[0] == "scroll":
            self._pan(int(args[1]) * (5 if args[2] == "pages" else 1))

    def _pan(self, n):
        v0, v1 = self.view
        step = (v1 - v0) * 0.12 * n
        self._set_view(v0 + step, v1 + step)

    def _tl_wheel(self, e):
        if e.state & 0x1:
            return
        self._zoom_at(e.x, 0.8 if e.delta > 0 else 1.25)

    def _zoom_center(self, f):
        x = self._x(self.t)
        if not (0 <= x <= self._w()):
            x = self._w() / 2
        self._zoom_at(x, f)

    def _zoom_at(self, x, f):
        if not self.info:
            return
        t = self._t(x)
        v0, v1 = self.view
        span = (v1 - v0) * f
        r = x / self._w()
        self._set_view(t - span * r, t - span * r + span)

    def _lane_image(self, w):
        """썸네일 띠 + 잘릴 구간 색을 입힌 이미지"""
        h = LANE_H
        arr = np.empty((h, w, 3), dtype=np.float32)
        arr[:] = (38, 42, 50)
        d = self._dur()
        a = self.analysis
        x_end = int(min(w, self._x(d)))
        if a is not None and len(a.thumbs):
            tw = int(round(analyzer.TW * h / analyzer.TH))
            for x in range(0, x_end, tw):
                th = a.thumb(self._t(x + tw / 2))
                if th is None:
                    continue
                tile = np.asarray(Image.fromarray(th).resize((tw, h), Image.BILINEAR), dtype=np.float32)
                xe = min(x + tw, x_end)
                arr[:, x:xe] = tile[:, :xe - x]
                arr[:, x:x + 1] *= 0.55
        v0, v1 = self.view
        for s in self.segs:
            if not s.get("cut") or s["end"] < v0 or s["start"] > v1:
                continue
            xa, xb = max(0, int(self._x(s["start"]))), min(w, int(self._x(s["end"])) + 1)
            if xb <= xa:
                xb = min(w, xa + 2)
            col = hex_rgb(analyzer.KIND_COLORS.get(s["kind"], "#999999"))
            arr[:, xa:xb] = arr[:, xa:xb] * 0.3 + col * 0.62
        return Image.fromarray(arr.clip(0, 255).astype(np.uint8))

    def draw_timeline(self):
        c = self.tl
        c.delete("all")
        w = self._w()
        c.create_rectangle(0, 0, w, RULER_H, fill=RULER_BG, outline="")
        if not self.info:
            c.create_text(w / 2, TL_H / 2 + 8, text="영상을 열면 여기에 잘라낼 구간이 표시됩니다.", fill=SUB, font=FONT)
            self.hbar.set(0, 1)
            return
        d = self._dur()
        v0, v1 = self.view
        self.hbar.set(v0 / d, v1 / d)
        span = v1 - v0
        step = next((st for st in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200)
                     if w / (span / st) >= 100), 7200)
        t = (int(v0 // step)) * step
        while t <= v1:
            x = self._x(t)
            if x >= 0:
                c.create_line(x, RULER_H - 9, x, RULER_H, fill="#5b616c")
                c.create_text(x + 4, 9, text=fftools.fmt_time(t, step < 1), anchor="w", fill=SUB, font=FONT_S)
                for k in range(1, 5):
                    xs = self._x(t + step * k / 5)
                    c.create_line(xs, RULER_H - 4, xs, RULER_H, fill="#3f444d")
            t += step
        # 썸네일 띠
        self.lane_photo = ImageTk.PhotoImage(self._lane_image(w))
        c.create_image(0, LANE_Y, image=self.lane_photo, anchor="nw")
        c.create_rectangle(0, LANE_Y, w, LANE_Y + LANE_H, outline="#30343c")
        # 결과 줄 (남는 부분 = 초록)
        c.create_rectangle(self._x(0), RES_Y, self._x(d), RES_Y + RES_H, fill="#2b8a5d", outline="")
        c.create_text(4, RES_Y + RES_H + 6, text="", fill=SUB)
        for i, s in enumerate(self.segs):
            if s["end"] < v0 or s["start"] > v1:
                continue
            xa, xb = self._x(s["start"]), self._x(s["end"])
            if xb - xa < 2:
                xb = xa + 2
            col = analyzer.KIND_COLORS.get(s["kind"], "#999")
            if s.get("cut"):
                c.create_rectangle(xa, RES_Y, xb, RES_Y + RES_H, fill="#3a1d22", outline="")
                c.create_rectangle(xa, LANE_Y, xb, LANE_Y + LANE_H, outline=col, width=1)
            else:
                c.create_rectangle(xa + 1, LANE_Y + 2, xb - 1, LANE_Y + LANE_H - 2, outline=col, dash=(4, 3), width=2)
            if xb - xa > 70:
                label = analyzer.KINDS.get(s["kind"], s["kind"]) + ("" if s.get("cut") else " (살림)")
                c.create_text(xa + 6, LANE_Y + 5, text=label, anchor="nw", fill="white", font=FONT_S)
                if xb - xa > 130:
                    c.create_text(xa + 6, LANE_Y + LANE_H - 5, text=f"{s['end'] - s['start']:.1f}초", anchor="sw",
                                  fill="#dddddd", font=FONT_S)
            if i == self.sel:
                c.create_rectangle(xa - 1, LANE_Y - 2, xb + 1, LANE_Y + LANE_H + 2, outline="white", width=2)
                for xe in (xa, xb):
                    c.create_rectangle(xe - 4, LANE_Y + LANE_H / 2 - 16, xe + 4, LANE_Y + LANE_H / 2 + 16,
                                       fill="white", outline="#222")
                    c.create_line(xe, LANE_Y + LANE_H / 2 - 8, xe, LANE_Y + LANE_H / 2 + 8, fill="#555")
        c.create_rectangle(self._x(0), CROP_Y, self._x(d), CROP_Y + CROP_H, fill="#1a1d22", outline="")
        vis = self._crop_vis() if self.crop else []
        for i, sg in enumerate(vis):
            if sg["end"] < v0 or sg["start"] > v1:
                continue
            xa, xb = self._x(sg["start"]), max(self._x(sg["start"]) + 3, self._x(sg["end"]))
            on = sg.get("on", True) and self.crop_var.get()
            col = CROP_COLS[i % len(CROP_COLS)]
            if on:
                c.create_rectangle(xa, CROP_Y + 1, xb - 1, CROP_Y + CROP_H - 1, fill=col, outline="")
            else:
                c.create_rectangle(xa + 1, CROP_Y + 2, xb - 2, CROP_Y + CROP_H - 2, outline="#6f7680", dash=(3, 2))
            lx = max(xa, 0) + 9
            room = min(xb, w) - lx
            full = layout._is_full(sg["rect"], self.crop["W"], self.crop["H"])
            txt = f"크롭 {i + 1}" + ("" if on else " (끔)")
            if room > 150:
                txt += "  ·  " + ("전체 화면" if full else f"{sg['rect'][2]}x{sg['rect'][3]}")
            if room > 48:
                c.create_text(lx, CROP_Y + CROP_H / 2, text=txt, anchor="w", fill="white" if on else SUB, font=FONT_S)
            elif room > 12:
                c.create_text((max(xa, 0) + min(xb, w)) / 2, CROP_Y + CROP_H / 2, text=str(i + 1), fill="white" if on else SUB,
                              font=FONT_S)
            if sg is self.csel:
                c.create_rectangle(xa, CROP_Y, xb, CROP_Y + CROP_H, outline="white", width=2)
                for xe in (xa, xb):
                    c.create_rectangle(xe - 3, CROP_Y + 4, xe + 3, CROP_Y + CROP_H - 4, fill="white", outline="#222")
        if self.crop is not None and not vis:
            c.create_text(w / 2, CROP_Y + CROP_H / 2, text="여기를 끌면 크롭 구간이 만들어집니다", fill=ui.DIM, font=FONT_S)
        if self.drag and self.drag[0] == "cnew":
            xa, xb = sorted((self._x(self.drag[1]), self._x(self.drag[2])))
            c.create_rectangle(xa, CROP_Y, xb, CROP_Y + CROP_H, fill="#ffffff", stipple="gray50", outline="white", width=2)
        x_end = self._x(d)
        if x_end < w:
            c.create_rectangle(x_end, LANE_Y, w, RES_Y + RES_H, fill=TL_BG, outline="")
        self._move_playhead(create=True)

    def _move_playhead(self, create=False):
        c = self.tl
        if not self.info:
            return
        x = self._x(self.t)
        if create or not c.find_withtag("ph"):
            c.delete("ph")
            c.create_line(x, 6, x, TL_H, fill=PLAYHEAD, width=2, tags=("ph", "phl"))
            c.create_polygon(x - 7, 2, x + 7, 2, x + 7, 12, x, 19, x - 7, 12, fill=PLAYHEAD, outline="",
                             tags=("ph", "phh"))
        else:
            c.coords("phl", x, 6, x, TL_H)
            c.coords("phh", x - 7, 2, x + 7, 2, x + 7, 12, x, 19, x - 7, 12)
            c.tag_raise("ph")

    def _edge_hit(self, x, y):
        if not (LANE_Y - 4 <= y <= LANE_Y + LANE_H + 4):
            return None
        order = list(range(len(self.segs)))
        if self.sel is not None:
            order.sort(key=lambda i: i != self.sel)
        best = None
        for i in order:
            s = self.segs[i]
            for which in ("start", "end"):
                dx = abs(self._x(s[which]) - x)
                if dx <= EDGE_PX and (best is None or dx < best[2]):
                    best = (i, which, dx)
            if best and best[0] == self.sel:
                break
        return best

    def _tl_hover(self, e):
        if not self.info or self.drag:
            return
        hit = self._edge_hit(e.x, e.y)
        on_crop = CROP_Y - 2 <= e.y <= CROP_Y + CROP_H + 2
        if not hit and on_crop and self.crop:
            hit = self._crop_edge_hit(e.x)
        if on_crop and not getattr(self, "_crop_hint", False):
            self._crop_hint = True
            self.status("크롭 줄: 끌기 = 새 크롭 구간 · 양 끝 끌기 = 길이 조절 · 두 번 클릭 = 영역 맞추기 · 오른쪽 클릭 = 더 많은 기능")
        elif not on_crop:
            self._crop_hint = False
        self.tl.config(cursor="sb_h_double_arrow" if hit else ("hand2" if e.y < RULER_H else ""))

    def _tl_press(self, e):
        if not self.info:
            return
        self.tl.focus_set()
        self.pause()
        if CROP_Y - 2 <= e.y <= CROP_Y + CROP_H + 2 and self.crop:
            ch = self._crop_edge_hit(e.x)
            if ch:
                self.drag = ("cedge",) + ch
                self.show_at(ch[0], fast=True)
                return
            self.drag = ("cpress", min(max(0.0, self._t(e.x)), self._dur()), e.x)
            return
        hit = self._edge_hit(e.x, e.y)
        if hit:
            i, which, _ = hit
            self.select(i, move=False)
            seg = self.segs[i]
            self.drag = ("edge", seg, which)
            self.show_at(seg[which] if which == "start" else max(0.0, seg[which] - 0.05), fast=True)
            return
        t = min(max(0.0, self._t(e.x)), self._dur())
        if LANE_Y <= e.y <= LANE_Y + LANE_H:
            for i, s in enumerate(self.segs):
                if s["start"] <= t <= s["end"]:
                    if i != self.sel:
                        self.select(i, move=False)
                    break
        self.drag = ("scrub",)
        self.show_at(t, fast=True)

    def _tl_motion(self, e):
        if not self.drag:
            return
        d = self._dur()
        w = self._w()
        if e.x > w - 8:            # 가장자리에서 끌면 화면 이동
            self._pan(0.25)
        elif e.x < 8:
            self._pan(-0.25)
        t = min(max(0.0, self._t(e.x)), d)
        if self.drag[0] == "scrub":
            self.show_at(t, fast=True)
            return
        if self.drag[0] == "cpress":
            if abs(e.x - self.drag[2]) < 6:
                return
            self.drag = ("cnew", self.drag[1], t)
        if self.drag[0] == "cnew":
            self.drag = ("cnew", self.drag[1], t)
            self.draw_timeline()
            self.show_at(t, fast=True)
            a, b = sorted(self.drag[1:3])
            self.status(f"새 크롭 구간 {fftools.fmt_time(a, True)} ~ {fftools.fmt_time(b, True)}")
            return
        if self.drag[0] == "cedge":
            _, t0, left, right = self.drag
            lo = (left["start"] + 0.5) if left else max([g["end"] for g in self.crop["segs"]
                                                          if g is not right and g["end"] <= t0 + 1e-6] + [0.0])
            hi = (right["end"] - 0.5) if right else min([g["start"] for g in self.crop["segs"]
                                                          if g is not left and g["start"] >= t0 - 1e-6] + [d])
            nt = round(min(max(t, lo), hi), 2)
            if left:
                left["manual"] = self._real(left)
                left["end"] = nt
            if right:
                right["manual"] = self._real(right)
                right["start"] = nt
            self.drag = ("cedge", nt, left, right)
            self.draw_timeline()
            self.show_at(nt, fast=True)
            self.status(f"크롭 구간 경계 {fftools.fmt_time(nt, True)}")
            return
        _, seg, which = self.drag
        idx = self.segs.index(seg)
        lo = self.segs[idx - 1]["end"] if idx > 0 else 0.0
        hi = self.segs[idx + 1]["start"] if idx + 1 < len(self.segs) else d
        if which == "start":
            seg["start"] = round(min(max(t, lo), seg["end"] - 0.2), 2)
            show = seg["start"]
        else:
            seg["end"] = round(max(min(t, hi), seg["start"] + 0.2), 2)
            show = max(0.0, seg["end"] - 0.05)
        seg["auto"] = False
        self.draw_timeline()
        self.show_at(show, fast=True)
        self.status(f"{'시작' if which == 'start' else '끝'} 경계 {fftools.fmt_time(seg[which], True)}"
                    f"  ·  구간 길이 {seg['end'] - seg['start']:.1f}초")

    def _tl_release(self, e):
        if self.drag and self.drag[0] == "edge":
            seg = self.drag[1]
            self._changed(seg)
        elif self.drag and self.drag[0] == "cedge":
            self._save_crop()
        elif self.drag and self.drag[0] == "cpress":
            t, self.drag = self.drag[1], None
            g = self._crop_at(t)
            if g is not None:
                self.show_side("crop")
            self._crop_pick(g, move=False)
            self.show_at(t)
        elif self.drag and self.drag[0] == "cnew":
            a, b = sorted(self.drag[1:3])
            self.drag = None
            if b - a >= 0.5:
                self._crop_make(a, b)
            else:
                self.draw_timeline()
        self.drag = None

    def _tl_double(self, e):
        if self.info and self.crop and CROP_Y - 2 <= e.y <= CROP_Y + CROP_H + 2:
            g = self._crop_at(self._t(e.x))
            if g is not None:
                self._crop_pick(g)
                if not self.crop_draw:
                    self.toggle_crop_draw()
            return
        self._set_view(0, self._dur())

    # ── 크롭 구간 손보기 ──
    def _crop_segs(self):
        if not self.crop:
            return []
        self.crop["segs"].sort(key=lambda g: g["start"])
        return self.crop["segs"]

    def _crop_edge_hit(self, x):
        """크롭 줄에서 구간 끝/시작 가까이(6px) → (경계 시각, 왼쪽 구간, 오른쪽 구간)"""
        segs = self._crop_segs()
        vis = self._crop_vis()
        best = None
        for g in vis:
            for which in ("start", "end"):
                tt = g[which]
                dx = abs(self._x(tt) - x)
                if dx <= 6 and (best is None or dx < best[0]):
                    best = (dx, tt)
        if best is None:
            return None
        tt = best[1]
        left = next((g for g in segs if abs(g["end"] - tt) < 0.02), None)
        right = next((g for g in segs if abs(g["start"] - tt) < 0.02), None)
        if left is not None and not self._real(left) and right is not None:
            left = None if abs(tt) < 1e-6 else left
        if tt <= 0.01 and right is not None:
            left = None
        if tt >= self._dur() - 0.01:
            right = None
        if left is None and right is None:
            return None
        return (tt, left, right)

    def _tl_menu(self, e):
        if not self.info or not (CROP_Y - 4 <= e.y <= CROP_Y + CROP_H + 4):
            return
        if self.analysis is None:
            return
        self.pause()
        t = min(max(0.0, self._t(e.x)), self._dur())
        if self.crop is None:
            W0, H0 = self._crop_wh()
            self.crop = {"W": W0, "H": H0, "segs": []}
        segs = self._crop_segs()
        sg = self._crop_at(t)
        m = ui.dark_menu(self.root)
        if sg is not None:
            i = segs.index(sg)
            prev = segs[i - 1] if i > 0 else None
            nxt = segs[i + 1] if i + 1 < len(segs) else None
            m.add_command(label=f"여기서 구간 나누기 ({fftools.fmt_time(t)})", command=lambda: self._crop_split(sg, t))
            m.add_command(label="이 구간 영역 맞추기", command=lambda: self._crop_redraw(sg, t))
            m.add_command(label="이 구간 크롭 끄기" if sg.get("on", True) else "이 구간 크롭 켜기",
                          command=lambda: self._crop_toggle(sg))
            m.add_separator()
            m.add_command(label="앞 구간과 합치기 (이 구간 영역으로)", command=lambda: self._crop_merge(sg, prev),
                          state="normal" if prev is not None else "disabled")
            m.add_command(label="뒤 구간과 합치기 (이 구간 영역으로)", command=lambda: self._crop_merge(sg, nxt),
                          state="normal" if nxt is not None else "disabled")
            m.add_separator()
            m.add_command(label="이 구간 지우기 (크롭 안 함)", command=lambda: self._crop_delete(sg))
        else:
            m.add_command(label="여기에 크롭 구간 만들기", command=lambda: (self.show_at(t), self.crop_add_here()))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _crop_done(self, msg, t=None):
        self._crop_on()
        self._save_crop()
        self.draw_timeline()
        self.show_at(self.t if t is None else t)
        self.status(msg)

    def _crop_split(self, sg, t):
        if t - sg["start"] < 0.5 or sg["end"] - t < 0.5:
            self.status("구간 끝에 너무 가까워서 나눌 수 없습니다.")
            return
        new = dict(sg)
        new["rect"] = list(sg["rect"])
        new["start"] = round(t, 2)
        sg["end"] = round(t, 2)
        sg["manual"] = new["manual"] = True
        self.crop["segs"].append(new)
        self.csel = new
        self._crop_done(f"{fftools.fmt_time(t)}에서 크롭 구간을 나눴습니다. '영역 그리기'로 뒤쪽 영역을 따로 맞추세요.", t)

    def _crop_redraw(self, sg, t):
        self.t = min(max(t, sg["start"]), sg["end"] - 0.05)
        self.csel = sg
        self.crop_draw = False
        self.toggle_crop_draw()

    def _crop_toggle(self, sg):
        sg["on"] = not sg.get("on", True)
        self._crop_done(f"이 구간 크롭을 {'켰습니다' if sg['on'] else '껐습니다'}.")

    def _crop_merge(self, sg, other):
        if other is None:
            return
        sg["start"], sg["end"] = min(sg["start"], other["start"]), max(sg["end"], other["end"])
        sg["manual"] = True
        self.crop["segs"].remove(other)
        self._crop_done(f"구간을 합쳤습니다 ({fftools.fmt_time(sg['start'])} ~ {fftools.fmt_time(sg['end'])}).")

    def _crop_delete(self, sg):
        self.crop["segs"].remove(sg)
        self._crop_done("이 구간은 크롭하지 않습니다.")

    # ════════════════ 저장 ════════════════
    def pick_dir(self):
        cur = self.dir_var.get().strip()
        d = filedialog.askdirectory(title="출력 폴더 선택", initialdir=cur or self.s.get("last_dir") or None,
                                    mustexist=False)
        if d:
            self.dir_var.set(os.path.normpath(d))
            self._save_settings_only()

    def _out_path(self, src, taken, out_dir=None):
        d = (self.dir_var.get().strip() if out_dir is None else out_dir) or os.path.dirname(src)
        stem = os.path.splitext(os.path.basename(src))[0]
        out = os.path.join(d, stem + "_편집.mp4")
        base, ext = os.path.splitext(out)
        i = 2
        while os.path.exists(out) or out in taken:
            out = f"{base} ({i}){ext}"
            i += 1
        return out

    def _mode(self):
        v = self.mode_var.get()
        return next((k for k, t in EXPORT_MODES if t == v), "auto")

    def export_current(self):
        if not self.path:
            messagebox.showinfo(APP_NAME, "먼저 영상을 추가해주세요.")
            return
        if self.analysis is None:
            messagebox.showinfo(APP_NAME, "분석이 끝난 뒤 내보낼 수 있습니다.")
            return
        self.start_export([self._item(self.path)], only=True)

    def export_all(self):
        todo = [it for it in self.items if it["include"] and it["state"] not in ("done", "missing")]
        if not todo:
            if any(it["include"] for it in self.items):
                if messagebox.askyesno(APP_NAME, "체크한 영상이 모두 이미 완료 상태입니다. 다시 내보낼까요?"):
                    for it in self.items:
                        if it["include"] and it["state"] == "done":
                            it["state"] = "ready"
                            it["out"] = ""
                            self._qrow(it)
                    todo = [it for it in self.items if it["include"] and it["state"] != "missing"]
            else:
                messagebox.showinfo(APP_NAME, "영상 목록에서 내보낼 영상을 체크(출력 칸)해주세요.")
            if not todo:
                return
        self.start_export(todo)

    def start_export(self, todo, only=False):
        """only: '이 영상만 내보내기' — 고른 것만 (출력 체크·완료 여부와 상관없이)"""
        if self.exporting or not todo:
            return
        d = self.dir_var.get().strip()
        if d and not os.path.isdir(d):
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                messagebox.showerror(APP_NAME, "출력 폴더를 만들 수 없습니다. 다른 폴더를 골라주세요.")
                return
        mode = self._mode()
        unrev = [it for it in todo if not it.get("reviewed")]
        names = "\n".join(f"  {i + 1}. {os.path.basename(it['path'])}" for i, it in enumerate(todo[:12]))
        if len(todo) > 12:
            names += f"\n  ... 외 {len(todo) - 12}개"
        how = {"auto": "자동 (H.265 원본은 무손실, 그 외는 H.265 인코딩)", "copy": "무손실",
               "encode": "H.265 인코딩"}[mode]
        resumed = sum(1 for it in todo if it["state"] == "paused")
        msg = (f"영상 {len(todo)}개를 순서대로 잘라서 저장합니다.\n\n{names}\n\n"
               f"저장 방식: {how}\n출력 폴더: {d or '각 원본과 같은 폴더'}")
        if resumed:
            msg += f"\n\n멈췄던 {resumed}개는 멈춘 곳부터 이어서 합니다."
        if len(todo) > 1:
            msg += "\n진행 중에 목록에 체크해서 넣은 영상도 이어서 처리합니다."
        if unrev:
            msg += f"\n\n※ 아직 열어보지 않은 영상 {len(unrev)}개는 자동으로 찾은 구간 그대로 잘립니다."
        if not messagebox.askyesno(APP_NAME, msg + "\n\n진행할까요?"):
            return
        self.pause()
        self.s["export_mode"] = mode
        try:
            self.s["quality"] = int(self.q_var.get())
        except Exception:
            pass
        self._save_state()
        # 백그라운드 분석은 멈춤 (내보내기에서 필요한 것만 분석)
        with self.aw_lock:
            self.aw_queue.clear()
            if self.aw_job:
                self.aw_job.cancel()
        for it in self.items:
            if it["state"] in ("wait", "analyzing") and it not in todo:
                it["state"] = "wait"
                self._qrow(it)
        self._set_exporting(True)
        self.prog.config(value=0)
        self.job = fftools.Job()
        job = self.job
        settings = dict(self.s)
        cur_path, cur_segs = self.path, [dict(x) for x in self.segs] if self.analysis is not None else None
        settings["out_dir_now"] = d
        for it in todo:
            if it["state"] == "error" or (only and it["state"] == "done"):
                it["state"] = "ready"
            if it["state"] != "paused":
                it["pct"] = 0.0
        self.batch_first = [it["path"] for it in todo]
        self.batch_tried = set()
        self.batch_only = only
        self._update_export_btn()
        threading.Thread(target=self._batch_work, args=(mode, settings, job), daemon=True).start()

    def _next_batch_item(self):
        """다음에 처리할 영상: 처음 고른 것들 먼저, 그 뒤 새로 체크된 것"""
        order = [self._item(p) for p in self.batch_first] + ([] if self.batch_only else list(self.items))
        for it in order:
            if it and (it["include"] or self.batch_only) and it["state"] not in ("done", "error", "missing") and it["path"] not in self.batch_tried:
                self.batch_tried.add(it["path"])
                return dict(it)
        return None

    def _batch_work(self, mode, settings, job):
        results = []
        k = 0
        while not job.cancelled:
            it = self._next_batch_item()
            if it is None:
                break
            k += 1
            path = it["path"]
            name = os.path.basename(path)
            out = it.get("out") or ""
            if not out or os.path.exists(out):
                out = self._out_path(path, set(), settings.get("out_dir_now", ""))
            left = 0 if self.batch_only else sum(1 for x in list(self.items) if x["include"] and x["state"] not in ("done", "error", "missing")
                       and x["path"] not in self.batch_tried)
            head = f"[{k}번째 · 남은 {left}개] {name}"

            def prog(r, m, path=path, head=head, part=(0.0, 1.0)):
                a0, a1 = part
                rr = a0 + (a1 - a0) * r
                self.post("item", path, {"state": "exporting", "pct": rr})
                self.post("bprog", rr, f"{head} — {m}{'  (일시정지)' if job.paused else ''}")

            try:
                self.post("item", path, {"state": "exporting", "out": out})
                info = fftools.probe(path)
                a = analyzer.analyze(path, info, settings, progress=lambda r, m: prog(r, m, part=(0.0, 0.3)), job=job)
                segs, _, _ = load_or_detect(path, a, info, settings,
                                            upgrade=exporter.encode_progress(path, out) <= 0, job=job,
                                            progress=lambda r, m: prog(r, m, part=(0.0, 0.3)))
                crop = None
                if settings.get("auto_crop", True):
                    plan = layout.get(path, info, a, job)
                    act = layout.active_segs(plan)
                    if act:
                        crop = {"W": plan["W"], "H": plan["H"], "segs": act}
                part = (0.0, 1.0)
                t_start = time.time()
                msg = exporter.export(path, info, segs, out, mode, settings,
                                      progress=lambda r, m: prog(r, m, part=part), job=job, crop=crop)
                try:
                    ncut = sum(1 for sg in segs if sg.get("cut")) if isinstance(segs, list) else 0
                    history.record(path, out, info, msg, ncut, crop, time.time() - t_start)
                    self.post("log_new")
                except Exception:
                    pass
                self.post("item", path, {"state": "done", "pct": 1.0, "out": out})
                results.append((path, out, True, msg.splitlines()[0] + size_note(path, out)))
            except Exception as e:
                if not job.cancelled:
                    errlog.write("내보내기", str(e) or type(e).__name__, path=path, exc=e)
                if job.cancelled:
                    pct = exporter.encode_progress(path, out)
                    self.post("item", path, {"state": "paused", "pct": pct, "out": out})
                    break
                self.post("item", path, {"state": "error", "msg": str(e)})
                results.append((path, out, False, str(e).splitlines()[0] if str(e) else "오류"))
        self.post("batch_done", results, job.cancelled)

    def _batch_done(self, results, cancelled):
        self._set_exporting(False)
        self._save_queue()
        ok = [r for r in results if r[2]]
        bad = [r for r in results if not r[2]]
        self.prog.config(value=1000 if ok and not cancelled else 0)
        head = "중지했습니다. (다음에 '이어서 내보내기'로 멈춘 곳부터 계속)" if cancelled else "모두 끝났습니다."
        lines = [f"{head}  완료 {len(ok)}개" + (f" · 실패 {len(bad)}개" if bad else "")]
        self.status(lines[0])
        for p, out, good, m in results[:15]:
            lines.append(f"{'✔' if good else '✖'} {os.path.basename(p)} — {m}")
        # 백그라운드 분석 다시 이어감
        for it in self.items:
            if it["state"] == "wait":
                self.queue_analysis(it["path"])
        if not results:
            return
        def ask():
            if messagebox.askyesno(APP_NAME, "\n".join(lines) + "\n\n저장된 폴더를 열까요?"):
                self.reveal(ok[-1][1])
        if ok:
            self.root.after(10, ask)
        else:
            self._alert("\n".join(lines))

    def cancel(self):
        if self.exporting and self.job:
            self.job.cancel()
            self.status("취소하는 중...")
        elif self.fg_job:
            self.fg_job.cancel()
            self.status("분석을 취소했습니다.")

    def reveal(self, path):
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path)])
        except Exception:
            pass

    def open_errlog(self):
        self.err_new = 0
        self.err_btn.config(text="오류 기록")
        self.err_btn.pack_forget()
        w = getattr(self, "err_win", None)
        if w is not None and w.winfo_exists():
            w.show()
            return
        self.err_win = ErrLogDialog(self)

    def open_log(self):
        w = getattr(self, "log_win", None)
        if w is not None and w.winfo_exists():
            w.show()
            return
        self.log_win = LogDialog(self)

    def on_close(self):
        if self.exporting and not messagebox.askyesno(
                APP_NAME, "작업 중입니다. 멈추고 닫을까요?\n\n다음에 켜서 '이어서 내보내기'를 누르면 멈춘 곳부터 계속합니다."):
            return
        if self.exporting:
            for it in self.items:
                if it["state"] == "exporting":
                    it["state"] = "paused"
                    it["pct"] = exporter.encode_progress(it["path"], it.get("out", ""))
        for j in (self.job, self.fg_job, self.aw_job):
            if j:
                j.cancel()
        with self.aw_lock:
            self.aw_queue.clear()
        self.player.stop()
        self.s["geometry"] = self.root.geometry()
        self._save_state()
        self._save_queue()
        self.root.destroy()

# 화면 비율로 짐작하는 기기 (녹화 해상도는 줄어들 수 있어도 비율은 그대로)
DEVICE_RATIOS = [
    (2208 / 1768, "폴드3 안쪽"),
    (2176 / 1812, "폴드4·5 안쪽"),
    (2160 / 1856, "폴드6 안쪽"),
    (2268 / 832, "폴드3·4 바깥"),
    (2316 / 904, "폴드5 바깥"),
    (2376 / 968, "폴드6 바깥"),
    (3120 / 1440, "S24U·일반 폰"),
]


def size_note(src, out):
    """결과 메시지용: 원본 → 결과 용량"""
    try:
        a, b = os.path.getsize(src), os.path.getsize(out)
        mb = lambda x: f"{x / 1073741824:.2f}GB" if x >= 1073741824 else f"{x / 1048576:.0f}MB"
        return f"  [{mb(a)} → {mb(b)}, {max(0, 100 - b * 100 // max(1, a))}% 줄어듦]"
    except OSError:
        return ""


def format_label(info):
    """목록 '형식' 칸: 코덱 해상도 · 비율로 짐작한 기기"""
    codec = {"hevc": "HEVC", "h264": "H264", "av1": "AV1", "vp9": "VP9"}.get(info.get("vcodec", ""),
                                                                           info.get("vcodec", "?").upper())
    w, h = info.get("disp_w") or info.get("width"), info.get("disp_h") or info.get("height")
    label = f"{codec} {w}×{h}"
    if w and h:
        r = max(w, h) / min(w, h)
        best = min(DEVICE_RATIOS, key=lambda d: abs(d[0] - r))
        if abs(best[0] - r) < 0.008:
            label += f" · ≈{best[1]}"        # 비율로 짐작한 것이라 ≈ 표시
    return label


def save_diagnostic(path, info, a, crop):
    """자동 크롭 문제 확인용: 화면 그림(썸네일) 없이 줄·칸별 숫자 통계만 바탕화면에 저장"""
    try:
        desk = os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desk):
            desk = os.path.dirname(path)
        stem = os.path.splitext(os.path.basename(path))[0][:40]
        out = os.path.join(desk, f"비디오컷_진단_{stem}.npz")
        keep = {k: v for k, v in (info or {}).items() if k != "path"}
        segs = getattr(save_diagnostic, "segs", None)
        meta = json.dumps({"version": VERSION, "info": keep, "crop": crop, "segs": segs,
                           "lay_win": analyzer.LAY_WIN, "grid": [analyzer.W, analyzer.H]}, ensure_ascii=False)
        np.savez_compressed(out, meta=np.array(meta), fps=a.fps, chg=a.chg, luma=a.luma, sharp=a.sharp,
                            bright=a.bright,
                            **{"lay_" + k: v for k, v in a.lay.items()})
        return out
    except Exception:
        return None


def dialog_base(win, app, title):
    win.title(title)
    win.transient(app.root)
    win.resizable(False, False)
    win.configure(bg=PANEL)
    f = ttk.Frame(win, style="Panel.TFrame", padding=18)
    f.pack(fill="both", expand=True)
    return f


class SettingsDialog(tk.Toplevel):
    FIELDS = [
        ("freeze_min", "멈춤으로 볼 최소 시간(초)", 0.5, 10, 0.1),
        ("freeze_ratio", "멈춤 민감도 — 화면 변화가 이 % 미만이면 멈춤", 0.05, 5, 0.05),
        ("wait_len", "이보다 긴 멈춤은 '대기 화면'으로 표시(초)", 2, 120, 1),
        ("black_luma", "검은 화면 밝기 기준(0~255)", 4, 60, 1),
        ("black_min", "검은 화면 최소 시간(초)", 0.2, 10, 0.1),
        ("blur_ratio", "흐림 기준 — 평소 선명도의 이 % 미만", 5, 80, 1),
        ("blur_min", "흐림 최소 시간(초)", 0.5, 30, 0.5),
        ("merge_gap", "잘릴 구간 사이가 이보다 짧으면 합침(초)", 0, 5, 0.1),
        ("analysis_fps", "분석할 때 1초에 볼 장면 수", 2, 15, 1),
    ]

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        f = dialog_base(self, app, "설정")
        ttk.Label(f, text="자동으로 찾는 기준", style="Head.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        self.vars = {}
        r = 1
        for key, label, lo, hi, inc in self.FIELDS:
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(app.s.get(key, analyzer.DEFAULTS[key])))
            ttk.Spinbox(f, from_=lo, to=hi, increment=inc, textvariable=v, width=8).grid(row=r, column=1, padx=8)
            self.vars[key] = (v, lo, hi)
            r += 1
        self.blur_on = tk.BooleanVar(value=bool(app.s.get("blur_on", True)))
        ttk.Checkbutton(f, text="흐림·가림 화면도 찾기", variable=self.blur_on).grid(row=r, column=0, sticky="w",
                                                                              pady=(6, 0))
        r += 1
        self.suspect_on = tk.BooleanVar(value=bool(app.s.get("suspect_on", True)))
        ttk.Checkbutton(f, text="'흐림 의심' 점선 표시 (자르지는 않음)", variable=self.suspect_on).grid(
            row=r, column=0, sticky="w")
        r += 1
        self.ticket_on = tk.BooleanVar(value=bool(app.s.get("ticket_on", True)))
        ttk.Checkbutton(f, text="티켓방 초대 화면 찾아 자르기", variable=self.ticket_on).grid(row=r, column=0, sticky="w")
        r += 1
        self.shade_on = tk.BooleanVar(value=bool(app.s.get("shade_on", True)))
        ttk.Checkbutton(f, text="알림창 내린 장면 찾아 자르기", variable=self.shade_on).grid(row=r, column=0, sticky="w")
        r += 1
        ttk.Label(f, text="그래픽카드", style="Head.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                                             pady=(14, 0))
        r += 1
        self.gpu = tk.BooleanVar(value=bool(app.s.get("use_gpu", True)))
        ttk.Checkbutton(f, text="분석·프리뷰·디코딩에 그래픽카드 사용(안 되면 자동으로 CPU)",
                        variable=self.gpu).grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1
        ttk.Label(f, text="H.265 인코더", style="Panel.TLabel").grid(row=r, column=0, sticky="w", pady=2)
        self.enc_names = [("auto", "자동 선택")] + [(e, exporter.ENC_NAMES[e]) for e in exporter.ENCODERS]
        self.enc = tk.StringVar(value=dict(self.enc_names).get(app.s.get("encoder", "auto"), "자동 선택"))
        ttk.Combobox(f, textvariable=self.enc, values=[n for _, n in self.enc_names], state="readonly",
                     width=18).grid(row=r, column=1, padx=8)
        r += 1
        ttk.Label(f, text="화면 배치", style="Head.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                                            pady=(14, 0))
        r += 1
        self.qpos = tk.StringVar(value=app.s.get("queue_pos", "left"))
        pf = ttk.Frame(f, style="Panel.TFrame")
        pf.grid(row=r, column=0, columnspan=2, sticky="w")
        ttk.Label(pf, text="영상 목록 위치", style="Panel.TLabel").pack(side="left")
        ttk.Radiobutton(pf, text="위로 보내기", value="top", variable=self.qpos).pack(side="left", padx=(10, 4))
        ttk.Radiobutton(pf, text="왼쪽으로 보내기", value="left", variable=self.qpos).pack(side="left")
        r += 1
        ttk.Label(f, text="자동 크롭·편집점 문제 알리기", style="Head.TLabel").grid(row=r, column=0, columnspan=2, sticky="w",
                                                                    pady=(14, 0))
        r += 1
        df = ttk.Frame(f, style="Panel.TFrame")
        df.grid(row=r, column=0, columnspan=2, sticky="w")
        ttk.Button(df, text="진단 파일 저장", command=self.save_diag).pack(side="left")
        ttk.Label(df, text="  지금 영상의 숫자 통계만 저장 (그림 없음)", style="Sub.TLabel").pack(side="left")
        r += 1
        bf = ttk.Frame(f, style="Panel.TFrame")
        bf.grid(row=r, column=0, columnspan=2, sticky="e", pady=(14, 0))
        ttk.Button(bf, text="기본값", command=self.reset).pack(side="left")
        ttk.Button(bf, text="저장", command=self.ok, style="Accent.TButton").pack(side="left", padx=6)
        ttk.Button(bf, text="닫기", command=self.destroy).pack(side="left")

    def save_diag(self):
        app = self.app
        if not app.path or app.analysis is None:
            messagebox.showinfo(APP_NAME, "먼저 문제가 있는 영상을 열어 분석이 끝난 뒤 눌러주세요.", parent=self)
            return
        save_diagnostic.segs = app.segs
        out = save_diagnostic(app.path, app.info, app.analysis, app.crop)
        if out:
            messagebox.showinfo(APP_NAME, f"진단 파일을 저장했습니다.\n\n{out}\n\n이 파일을 채팅에 첨부해 주세요. "
                                          "화면 그림은 들어 있지 않고 줄·칸별 숫자 통계만 있습니다.", parent=self)
            app.reveal(out)
        else:
            messagebox.showerror(APP_NAME, "진단 파일을 저장하지 못했습니다.", parent=self)

    def reset(self):
        for key, (v, _, _) in self.vars.items():
            v.set(str(analyzer.DEFAULTS[key]))
        self.blur_on.set(True)
        self.ticket_on.set(True)
        self.suspect_on.set(True)
        self.shade_on.set(True)
        self.gpu.set(True)
        self.enc.set("자동 선택")

    def ok(self):
        s = self.app.s
        for key, (v, lo, hi) in self.vars.items():
            try:
                x = float(v.get())
            except ValueError:
                messagebox.showerror(APP_NAME, "숫자를 확인해주세요.", parent=self)
                return
            x = min(max(x, lo), hi)
            s[key] = int(x) if key in ("analysis_fps", "black_luma", "blur_ratio") else x
        s["blur_on"] = self.blur_on.get()
        s["ticket_on"] = self.ticket_on.get()
        s["suspect_on"] = self.suspect_on.get()
        s["shade_on"] = self.shade_on.get()
        s["use_gpu"] = self.gpu.get()
        s["encoder"] = next((k for k, n in self.enc_names if n == self.enc.get()), "auto")
        pos_changed = self.qpos.get() != s.get("queue_pos", "left")
        s["queue_pos"] = self.qpos.get()
        save_settings(s)
        self.destroy()
        if pos_changed:
            self.app._apply_qpos()
        if self.app.analysis and messagebox.askyesno(APP_NAME, "바꾼 기준으로 지금 영상에서 다시 찾을까요?"):
            self.app.redetect()


class ErrLogDialog(tk.Toplevel):
    """오류 기록 보기·복사 — 복사해서 채팅에 붙여 넣으면 원인을 바로 찾을 수 있음"""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("오류 기록")
        self.configure(bg=PANEL)
        self.geometry("900x620")
        self.minsize(600, 360)
        top = ttk.Frame(self, style="Panel.TFrame", padding=(14, 10))
        top.pack(fill="x")
        self.cnt_lbl = ttk.Label(top, text="", style="Head.TLabel")
        self.cnt_lbl.pack(side="left")
        ttk.Button(top, text="닫기", command=self._close).pack(side="right")
        ttk.Button(top, text="기록 비우기", command=self._clear).pack(side="right", padx=6)
        ttk.Button(top, text="폴더 열기", command=self._open_dir).pack(side="right")
        ttk.Button(top, text="전체 복사", command=lambda: self._copy(None)).pack(side="right", padx=6)
        ttk.Button(top, text="최근 5건 복사", command=lambda: self._copy(5), style="Accent.TButton").pack(side="right")
        ttk.Label(self, text="  복사한 뒤 채팅에 그대로 붙여 넣어 주세요. (영상 화면은 들어 있지 않고 파일 이름과 오류 내용만 있습니다)",
                  style="Panel.TLabel", foreground=SUB).pack(fill="x", padx=12)
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        self.txt = tk.Text(body, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", wrap="word",
                           font=("Consolas", 10))
        sb = ttk.Scrollbar(body, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", self._close)
        self.reload()

    def reload(self):
        es = errlog.entries()
        self.cnt_lbl.config(text=f"오류 {len(es)}건" if es else "남은 오류가 없습니다.")
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("end", "\n".join(es) if es else "아직 기록된 오류가 없습니다.")
        self.txt.config(state="disabled")
        self.txt.see("end")

    def show(self):
        self.deiconify()
        self.lift()
        self.reload()

    def _copy(self, n):
        es = errlog.entries()
        if not es:
            return
        text = "\n".join(es if n is None else es[-n:])
        self.clipboard_clear()
        self.clipboard_append(text)
        self.cnt_lbl.config(text=f"{len(es) if n is None else min(n, len(es))}건을 복사했습니다")

    def _clear(self):
        if messagebox.askyesno(APP_NAME, "오류 기록을 모두 지울까요?", parent=self):
            errlog.clear()
            self.reload()

    def _open_dir(self):
        try:
            os.startfile(os.path.dirname(errlog.log_file()))
        except Exception:
            pass

    def _close(self, _e=None):
        self.withdraw()


class LogDialog(tk.Toplevel):
    """변환 기록: 날짜별로 쌓인 전·후 결과 (썸네일, 길이, 용량, 형식)"""
    ROW, HEAD, TW, TH = 118, 40, 160, 90

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("변환 기록")
        self.configure(bg=PANEL)
        self.geometry(app.s.get("log_geometry", "1040x760"))
        self.minsize(760, 400)
        top = ttk.Frame(self, style="Panel.TFrame", padding=(14, 10))
        top.pack(fill="x")
        self.sum_lbl = ttk.Label(top, text="", style="Head.TLabel")
        self.sum_lbl.pack(side="left")
        ttk.Button(top, text="닫기", command=self._close).pack(side="right")
        ttk.Button(top, text="기록 폴더 열기", command=self._open_dir).pack(side="right", padx=6)
        ttk.Button(top, text="새로 고침", command=self.reload).pack(side="right")
        ttk.Label(self, text="  두 번 클릭하면 결과 파일이 있는 폴더를 엽니다. (목록을 지우거나 프로그램을 다시 켜도 기록은 남습니다)",
                  style="Panel.TLabel", foreground=SUB).pack(fill="x", padx=12)
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        self.cv = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(int(-e.delta / 40) or (-1 if e.delta > 0 else 1), "units"))
        self.cv.bind("<Button-4>", lambda e: self.cv.yview_scroll(-3, "units"))
        self.cv.bind("<Button-5>", lambda e: self.cv.yview_scroll(3, "units"))
        self.cv.bind("<Double-Button-1>", self._dbl)
        self.cv.bind("<Configure>", lambda e: self._draw() if abs(e.width - getattr(self, "_cw", 0)) > 20 else None)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", self._close)
        self.imgs = {}
        self.rows = []
        self.reload()

    def _close(self, _e=None):
        """닫기 = 창을 숨김 (윈도우에서 창을 부수면 테두리만 남는 경우가 있어 숨겼다가 다시 씀)"""
        try:
            if self.state() == "normal":
                self.app.s["log_geometry"] = self.geometry()
        except Exception:
            pass
        try:
            self.grab_release()
        except Exception:
            pass
        self.withdraw()
        try:
            self.app.root.focus_force()
        except Exception:
            pass

    def show(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self.reload()

    def _open_dir(self):
        try:
            os.startfile(history.base_dir())
        except Exception:
            pass

    def _img(self, name):
        if not name:
            return None
        if name in self.imgs:
            return self.imgs[name]
        im = None
        try:
            from PIL import Image, ImageTk
            src = Image.open(history.thumb_path(name)).convert("RGB")
            src.thumbnail((self.TW, self.TH))            # 비율 그대로 (늘리지 않음)
            box = Image.new("RGB", (self.TW, self.TH), (0, 0, 0))
            box.paste(src, ((self.TW - src.width) // 2, (self.TH - src.height) // 2))
            im = ImageTk.PhotoImage(box)
        except Exception:
            im = None
        self.imgs[name] = im
        return im

    def reload(self):
        self.items = history.load()
        n = len(self.items)
        a = sum(x.get("src_size", 0) for x in self.items)
        b = sum(x.get("out_size", 0) for x in self.items)
        cut = sum(max(0.0, x.get("src_dur", 0) - x.get("out_dur", 0)) for x in self.items)
        self.sum_lbl.config(text=(f"전체 {n}개  ·  원본 {history.mb(a)} → 결과 {history.mb(b)}"
                                  f"  ({max(0, 100 - b * 100 // max(1, a))}% 줄어듦)  ·  잘라낸 시간 {_hms(cut)}")
                            if n else "아직 변환 기록이 없습니다. 내보내기가 끝날 때마다 여기에 쌓입니다.")
        self._draw()
        self.cv.update_idletasks()
        self.cv.yview_moveto(1.0)                     # 가장 최근 것이 보이게

    def _draw(self):
        cv = self.cv
        cv.delete("all")
        self.rows = []
        W = max(700, cv.winfo_width())
        self._cw = W          # (_w 는 tkinter 내부 창 이름이라 쓰면 안 됨 — 닫아도 테두리만 남던 원인)
        y = 6
        by_day = {}
        for e in self.items:
            by_day.setdefault(e.get("time", "")[:10], []).append(e)
        wk = "월화수목금토일"
        for day in sorted(by_day):
            es = by_day[day]
            try:
                dname = wk[time.strptime(day, "%Y-%m-%d").tm_wday]
            except Exception:
                dname = ""
            a = sum(x.get("src_size", 0) for x in es)
            b = sum(x.get("out_size", 0) for x in es)
            cv.create_rectangle(0, y, W, y + self.HEAD - 6, fill=PANEL2, outline="")
            cv.create_text(14, y + (self.HEAD - 6) // 2, anchor="w", fill=ACCENT, font=FONT_B,
                           text=f"{day} ({dname})   ·   {len(es)}개   ·   {history.mb(a)} → {history.mb(b)}")
            y += self.HEAD
            for e in es:
                self._row(e, y, W)
                y += self.ROW
        cv.configure(scrollregion=(0, 0, W, max(y, 10)))

    def _row(self, e, y, W):
        cv = self.cv
        cv.create_rectangle(0, y, W, y + self.ROW - 8, fill=PANEL, outline="")
        x = 12
        ty = y + (self.ROW - 8 - self.TH) // 2
        for k, lab in (("th_src", "전"), ("th_out", "후")):
            im = self._img(e.get(k))
            cv.create_rectangle(x, ty, x + self.TW, ty + self.TH, fill="black", outline=LINE)
            if im:
                cv.create_image(x, ty, anchor="nw", image=im)
            cv.create_text(x + 4, ty + 3, anchor="nw", text=lab, fill="white", font=FONT_S)
            x += self.TW + 8
        x += 8
        sd, od = e.get("src_dur", 0), e.get("out_dur", 0)
        ss, os_ = e.get("src_size", 0), e.get("out_size", 0)
        name = os.path.basename(e.get("src", ""))
        cv.create_text(x, y + 10, anchor="nw", text=name, fill=TEXT, font=FONT_B, width=W - x - 110)
        cv.create_text(W - 14, y + 10, anchor="ne", text=e.get("time", "")[11:16], fill=SUB, font=FONT_S)
        extra = f"  ({_hms(max(0.0, sd - od))} 잘림" + (f", {e['cuts']}곳" if e.get("cuts") else "") + ")"
        lines = [
            (f"길이   {_hms(sd)} → {_hms(od)}{extra if sd - od >= 0.5 else ''}", TEXT),
            (f"용량   {history.mb(ss)} → {history.mb(os_)}   ({max(0, 100 - os_ * 100 // max(1, ss))}% 줄어듦)", ACCENT),
            (f"형식   {e.get('src_fmt', '')} → {e.get('out_fmt', '')}" + ("   ·   크롭" if e.get("crop") else "")
             + (f"   ·   걸린 시간 {_hms(e['elapsed'])}" if e.get("elapsed") else ""), SUB),
            (e.get("out", ""), SUB),
        ]
        yy = y + 32
        for t, c in lines:
            cv.create_text(x, yy, anchor="nw", text=t, fill=c, font=FONT_S, width=W - x - 20)
            yy += 18
        self.rows.append((y, y + self.ROW, e))

    def _dbl(self, ev):
        yy = self.cv.canvasy(ev.y)
        for a, b, e in self.rows:
            if a <= yy < b:
                out = e.get("out", "")
                try:
                    if os.path.isfile(out):
                        subprocess.Popen(["explorer", "/select,", os.path.normpath(out)])
                    elif os.path.isdir(os.path.dirname(out)):
                        os.startfile(os.path.dirname(out))
                except Exception:
                    pass
                return


def _hms(sec):
    sec = int(round(sec or 0))
    h, r = divmod(sec, 3600)
    m, s_ = divmod(r, 60)
    return f"{h}:{m:02d}:{s_:02d}" if h else f"{m}:{s_:02d}"


class UpdateDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        f = dialog_base(self, app, "업데이트 확인")
        ttk.Label(f, text=f"지금 버전: {VERSION}", style="Head.TLabel").pack(anchor="w")
        self.msg = ttk.Label(f, text="새 버전을 확인하는 중...", wraplength=380, justify="left", style="Panel.TLabel")
        self.msg.pack(anchor="w", pady=(10, 6))
        self.prog = ttk.Progressbar(f, mode="indeterminate", length=380)
        self.prog.pack(fill="x")
        self.prog.start(12)
        self.notes = tk.Text(f, height=7, width=52, wrap="word", font=FONT_S, relief="flat", bd=0,
                             bg=PANEL2, fg=TEXT)
        self.btns = ttk.Frame(f, style="Panel.TFrame")
        self.btns.pack(fill="x", pady=(12, 0))
        ttk.Button(self.btns, text="닫기", command=self.destroy).pack(side="right")
        self.q = []
        threading.Thread(target=self._check, daemon=True).start()
        self.after(100, self._poll)

    def _check(self):
        try:
            info = updater.latest_release()
        except Exception as e:
            errlog.write("업데이트 확인", f"{type(e).__name__}: {e}")
            if getattr(e, "code", None) == 404:
                self.q.append(("err", "업데이트 정보를 찾을 수 없습니다. (저장소가 비공개이거나 아직 배포된 버전이 없음)"))
            else:
                self.q.append(("err", f"새 버전을 확인하지 못했습니다. 인터넷 연결을 확인해주세요.\n({e})"))
            return
        if not updater.is_newer(info["tag"], VERSION):
            self.q.append(("latest", f"최신 버전을 쓰고 있습니다. ({info['tag'] or VERSION})"))
            return
        if not info["url"]:
            self.q.append(("err", f"새 버전 {info['tag']}의 설치 파일이 아직 준비되지 않았습니다. 잠시 뒤 다시 눌러주세요."))
            return
        self.q.append(("found", info))
        if not updater.is_frozen():
            self.q.append(("err", "개발용 실행이라 자동 적용은 건너뜁니다."))
            return
        try:
            p = updater.download(info["url"], lambda g, t: self.q.append(("prog", g, t or info["size"])))
            self.q.append(("apply", p))
        except Exception as e:
            errlog.write("업데이트 받기", f"{type(e).__name__}: {e}", exc=e)
            self.q.append(("err", f"업데이트 중 문제가 생겼습니다.\n{e}"))

    def _poll(self):
        while self.q:
            m = self.q.pop(0)
            k = m[0]
            if k in ("err", "latest"):
                self.prog.stop()
                self.prog.config(mode="determinate", value=100 if k == "latest" else 0)
                self.msg.config(text=m[1])
                if k == "latest":
                    self.app.upd_btn.config(text="업데이트 확인")
            elif k == "found":
                info = m[1]
                self.msg.config(text=f"새 버전 {info['tag']}이 있습니다. 자동으로 내려받아 적용합니다.")
                if info["notes"].strip():
                    self.notes.insert("1.0", "바뀐 점\n" + info["notes"].strip())
                    self.notes.config(state="disabled")
                    self.notes.pack(fill="x", pady=(8, 0), before=self.btns)
                self.prog.stop()
                self.prog.config(mode="determinate", value=0, maximum=100)
            elif k == "prog":
                g, t = m[1], m[2]
                if t:
                    self.prog.config(value=g * 100 / t)
                    self.msg.config(text=f"내려받는 중... {g / 1048576:.1f} / {t / 1048576:.1f} MB")
            elif k == "apply":
                self.msg.config(text="설치 중입니다. 관리자 확인 창이 뜨면 '예'를 눌러주세요.\n설치가 끝나면 자동으로 다시 켜집니다.")
                self.update()
                try:
                    updater.run_setup(m[1])
                except Exception as e:
                    self.msg.config(text=f"설치 파일을 실행하지 못했습니다.\n{e}")
                    return
                self.app.exporting = False
                self.app.on_close()
                return
        if self.winfo_exists():
            self.after(100, self._poll)


def _ticket_test():
    """티켓방: 화면 배치별 탐지, 비슷한 주황 물건 제외, 예전에 고친 영상에 한 번만 더해지는지"""
    import tempfile
    d = tempfile.mkdtemp(prefix="videocut_ticket_")
    ok = True
    #   이름, 화면 크기, 영상 영역(x,y,w,h), 초대 화면이 나오는지
    cases = (("land", 1110, 540, (0, 0, 1110, 540), True), ("side", 1110, 540, (60, 40, 760, 400), True),
             ("tall", 540, 1320, (0, 80, 540, 432), True), ("decoy", 1110, 540, (0, 0, 1110, 540), False))
    for name, W, H, (x, y, w, h), real in cases:
        p = os.path.join(d, name + ".mp4")
        on = "enable='between(t,20,33.9)'"
        bx, by, bw, bh = int(w * .34), int(h * .75), int(w * .32), int(h * .12)
        if real:
            card = (f",gblur=sigma=30:{on},eq=brightness=-0.25:contrast=0.5:{on},"
                    f"drawbox=x={int(w * .31)}:y={int(h * .35)}:w={int(w * .38)}:h={int(h * .19)}:c=0xffb900:"
                    f"t={max(2, h // 180)}:{on},drawbox=x={bx}:y={by}:w={bw}:h={bh}:c=0xffb900:t=fill:{on},"
                    f"drawbox=x={bx + bw // 5}:y={by + bh // 3}:w={bw * 3 // 5}:h={bh // 3}:c=0x5a4000:t=fill:{on}")
        else:               # 늘 떠 있는 주황 버튼
            card = f",drawbox=x={bx}:y={by}:w={bw}:h={bh}:c=0xffb900:t=fill"
        g = (f"color=c=0x1c1c1c:s={W}x{H}:r=10:d=60[bg];mandelbrot=s={w // 2 * 2}x{h // 2 * 2}:r=10:end_scale=0.02,"
             f"trim=duration=60,hue=s=0.3{card}[v];[bg][v]overlay={x}:{y}:shortest=1[o]")
        rc, _, err = fftools.run([fftools.FFMPEG, "-y", "-v", "error", "-nostdin", "-filter_complex", g, "-map", "[o]",
                                  "-c:v", "libx264", "-preset", "ultrafast", "-g", "20", "-pix_fmt", "yuv420p", p],
                                 timeout=300)
        if rc:
            print("ticket sample FAIL", err[-300:], flush=True)
            return False
        info = fftools.probe(p)
        a = analyzer.analyze(p, info, dict(analyzer.DEFAULTS))
        got = []            # 흐림 규칙으로 이미 잘린 것과 상관없이 티켓 탐지만 봄
        analyzer.add_tickets(got, a, info["duration"], ticket_times(p, a, info, {}))
        good = (len(got) == 1 and got[0]["cut"] and abs(got[0]["start"] - 20) <= 0.25 and abs(got[0]["end"] - 34) <= 0.25
                ) if real else not got
        print("ticket", name, [(g["start"], g["end"], g["cut"]) for g in got], "ok" if good else "FAIL", flush=True)
        ok = ok and good
        if name == "land":
            mine = {"start": 3.0, "end": 6.0, "kind": "manual", "cut": True, "auto": False}
            with open(segs_file(p, int(a.fps)), "w", encoding="utf-8") as f:
                json.dump([mine], f)
            s1, r1, n1 = load_or_detect(p, a, info, {})
            s2 = [g for g in s1 if g["kind"] != "ticket"]           # 사용자가 지운 경우 다시 생기면 안 됨
            with open(segs_file(p, int(a.fps)), "w", encoding="utf-8") as f:
                json.dump(s2, f)
            s3, _, n3 = load_or_detect(p, a, info, {})
            up = r1 and n1 == 1 and mine in s1 and n3 == 0 and s3 == [mine]
            # 예전 버전이 조각내 저장해 둔 것 → 한 번 하나로 이음
            T = {"kind": "ticket", "cut": True, "auto": True}
            with open(segs_file(p, int(a.fps)), "w", encoding="utf-8") as f:
                json.dump([mine, {**T, "start": 20.0, "end": 23.0}, {**T, "start": 24.0, "end": 27.0},
                           {**T, "start": 31.0, "end": 34.0}], f)
            os.remove(segs_file(p, int(a.fps)) + ".t4")
            s4, _, n4 = load_or_detect(p, a, info, {})
            up = up and n4 == 1 and len(s4) == 2 and s4[0] == mine and abs(s4[1]["start"] - 20) <= 0.25 \
                and abs(s4[1]["end"] - 34) <= 0.25
            print("ticket upgrade", "ok" if up else "FAIL", flush=True)
            ok = ok and up
    return ok


def _join_test():
    """조각난 티켓방 잇기: 가까운 조각만, 직접 고친 구간은 그대로"""
    def T(st, en, **k):
        return {"start": st, "end": en, "kind": "ticket", "cut": True, "auto": True, **k}
    sus = {"start": 98.0, "end": 112.0, "kind": "blur2", "cut": False, "auto": True}
    keep = {"start": 303.0, "end": 305.0, "kind": "manual", "cut": False, "auto": False}
    segs = [sus, T(100, 108), T(109, 120), T(123, 150), T(200, 210), T(290, 302), keep, T(306, 320)]
    n = analyzer.join_tickets(segs)
    got = [(g["kind"], g["start"], g["end"]) for g in segs]
    ok = n == 2 and got == [("ticket", 100, 150), ("ticket", 200, 210), ("ticket", 290, 302),
                            ("manual", 303.0, 305.0), ("ticket", 306, 320)] and analyzer.join_tickets(segs) == 0
    print("ticket join", "ok" if ok else f"FAIL {n} {got}", flush=True)
    return ok


def _shade_test():
    """알림창: 그려 만든 빠른 설정 화면을 덮은 영상에서 구간이 맞는지, 저장본에 한 번만 더해지는지"""
    import tempfile
    from PIL import ImageDraw
    d = tempfile.mkdtemp(prefix="videocut_shade_")
    ok = True
    for name, W, H, pw in (("fold", 1080, 1298, 1080), ("land", 1920, 934, 1086)):
        k = pw / 885
        ph = min(H, int(761 * k))
        im = Image.new("RGB", (pw * 2, ph * 2), (92, 88, 90))
        dr = ImageDraw.Draw(im)
        z = 2 * k
        for i, x in enumerate((152, 267, 382, 498, 613, 729)):
            dr.ellipse([(x - 25) * z, 64 * z, (x + 25) * z, 114 * z], fill=(70, 195, 175) if i in (0, 1, 4) else (70, 66, 68))
            dr.rectangle([(x - 8) * z, 80 * z, (x + 8) * z, 98 * z], fill="white")
        dr.rounded_rectangle([127 * z, 131 * z, 755 * z, 180 * z], 24 * z, fill=(130, 126, 128))
        dr.rounded_rectangle([127 * z, 320 * z, 755 * z, 502 * z], 30 * z, fill=(110, 30, 38))
        dr.rounded_rectangle([127 * z, 544 * z, 755 * z, 630 * z], 40 * z, fill=(238, 238, 238))
        png = os.path.join(d, name + ".png")
        im.resize((pw, ph), Image.LANCZOS).save(png)
        p = os.path.join(d, name + ".mp4")
        on = "enable='between(t,12,17.9)'"
        g = (f"testsrc2=s={W}x{H}:r=10:d=40,gblur=sigma=25:{on}[v];"
             f"[v][0:v]overlay=(W-w)/2:'min(0,(t-12)/0.4*h-h)':{on}[o]")
        rc, _, err = fftools.run([fftools.FFMPEG, "-y", "-v", "error", "-nostdin", "-i", png, "-filter_complex", g,
                                  "-map", "[o]", "-t", "40", "-c:v", "libx264", "-preset", "ultrafast", "-g", "20",
                                  "-pix_fmt", "yuv420p", p], timeout=300)
        if rc:
            print("shade sample FAIL", err[-300:], flush=True)
            return False
        info = fftools.probe(p)
        a = analyzer.analyze(p, info, dict(analyzer.DEFAULTS))
        got = shade_runs(p, a, info, {})
        good = len(got) == 1 and abs(got[0][0] - 12) <= 0.6 and abs(got[0][1] - 18) <= 0.8
        mine = {"start": 3.0, "end": 6.0, "kind": "manual", "cut": True, "auto": False}
        sf = segs_file(p, int(a.fps))
        with open(sf, "w", encoding="utf-8") as f:
            json.dump([mine], f)
        s1, _, n1 = load_or_detect(p, a, info, {})
        with open(sf, "w", encoding="utf-8") as f:
            json.dump([mine], f)
        s2, _, n2 = load_or_detect(p, a, info, {})
        # 예전 버전이 잘못 자른 알림창 구간은 지우고 진짜만 남김 (내보내다 멈춘 영상도)
        os.replace(sf + ".s2", sf + ".sh")
        old = [{"start": x, "end": x + 2.0, "kind": "shade", "cut": True, "auto": True} for x in (9.0, 14.0, 25.0, 30.0)]
        with open(sf, "w", encoding="utf-8") as f:
            json.dump([mine] + old, f)
        s5, _, _ = load_or_detect(p, a, info, {}, upgrade=False)
        fix = [g for g in s5 if g["kind"] == "shade"]
        fixed = mine in s5 and len(fix) == 1 and abs(fix[0]["start"] - 12) <= 0.6 and abs(fix[0]["end"] - 18) <= 0.8
        up = n1 == 1 and mine in s1 and s1[1]["kind"] == "shade" and n2 == 0 and s2 == [mine] and fixed
        print("shade", name, got, "ok" if good else "FAIL", "upgrade", "ok" if up else "FAIL", flush=True)
        ok = ok and good and up
    return ok


def _bulk_test(app, pump):
    """많은 영상 한꺼번에 추가·빠른 이동·'이 영상만' 내보내기·드라이브 빠짐 점검"""
    import shutil
    import tempfile
    import time
    d = tempfile.mkdtemp(prefix="videocut_bulk_")
    base = os.path.join(d, "v000.mp4")
    rc, _, err = fftools.run([fftools.FFMPEG, "-y", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                              "testsrc2=s=320x180:r=30:d=6", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
                              "-pix_fmt", "yuv420p", base], timeout=60)
    paths = [base]
    for k in range(1, 60):
        paths.append(os.path.join(d, f"v{k:03d}.mp4"))
        shutil.copy(base, paths[-1])
    live, peak, lock, real = [0], [0], threading.Lock(), fftools._probe

    def probe(p):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        try:
            return real(p)
        finally:
            with lock:
                live[0] -= 1
    fftools._probe = probe
    try:
        app.add_files(paths)
        for p in paths[:12]:
            app.switch_to(p)
            pump(0.05)
        end = time.time() + 240
        while time.time() < end and not all(it.get("fmt") and it["state"] == "ready" for it in app.items):
            pump(0.1)
    finally:
        fftools._probe = real
    ready = all(it["state"] == "ready" for it in app.items)
    out = os.path.join(d, "out")
    app.dir_var.set(out)
    app._item(app.path)["include"] = False
    app.export_current()
    end = time.time() + 120
    while app.exporting and time.time() < end:
        pump(0.1)
    pump(0.3)
    only = len([f for f in os.listdir(out) if f.endswith(".mp4")]) == 1
    # 드라이브가 빠졌다 다시 연결됨
    app._item(paths[5])["state"] = "done"
    app._save_queue()
    os.rename(paths[5], paths[5] + ".off")
    q = [dict(x) for x in app.s["queue"]]
    app.remove_item([it["path"] for it in app.items])
    app.s["queue"] = q
    app._restore_queue()
    gone = app._item(paths[5]) and app._item(paths[5])["state"] == "missing"
    app._save_queue()
    os.rename(paths[5] + ".off", paths[5])
    app._recheck_missing()
    back = app._item(paths[5])["state"] == "done"
    app.remove_item([it["path"] for it in app.items])
    pump(0.5)
    ok = rc == 0 and ready and peak[0] <= 6 and only and bool(gone) and back
    print(f"bulk: ready={ready} peak={peak[0]} only={only} missing={bool(gone)} back={back} ok={ok}", flush=True)
    return ok


def _speed_test(app):
    """타임라인을 다시 그리는 시간 — 화면 부품이 무거워지면 여기서 걸림"""
    import time
    app.root.update()
    t = time.perf_counter()
    for _ in range(15):
        app.draw_timeline()
        app.root.update()
    ms = (time.perf_counter() - t) / 15 * 1000
    print(f"draw speed: {ms:.1f} ms", flush=True)
    return ms < 90


def _multi_crop_test(app, pump):
    """크롭 구간 여러 개: 크롭 줄을 끌어 가운데에 새 구간 → 영역 따로 → 저장 결과가 구간마다 다른지, 실행 취소"""
    import tempfile
    E = type("E", (), {})
    d = app._dur()
    app._set_view(0, d)
    a = E()
    a.x, a.y, a.state = app._x(8.0), CROP_Y + 5, 0
    app._tl_press(a)
    a.x = app._x(13.0)
    app._tl_motion(a)
    app._tl_release(a)
    pump(0.8)
    v = app._crop_vis()
    three = len(v) == 3 and app.csel is v[1] and app.crop_draw and abs(v[1]["start"] - 8) < 0.2 and abs(v[1]["end"] - 13) < 0.2
    W0, H0 = app.crop["W"], app.crop["H"]
    old = list(v[0]["rect"])
    # 오른쪽 아래 모서리를 안쪽으로 끌어 크기만 줄임
    gx, gy, gw, gh = app.pv_geom
    x, y, w, h = v[1]["rect"]
    a.x, a.y = gx + (x + w) / W0 * gw, gy + (y + h) / H0 * gh
    app._pv_press(a)
    a.x, a.y = gx + (x + w * 0.6) / W0 * gw, gy + (y + h * 0.6) / H0 * gh
    app._pv_motion(a)
    app._pv_release(a)
    app.toggle_crop_draw()
    v = app._crop_vis()
    sized = abs(v[1]["rect"][2] - w * 0.6) <= W0 * 0.02 and v[0]["rect"] == old and v[2]["rect"] == old
    rows = len(app.ctree.get_children()) == 3
    app.undo()
    back = app._crop_vis()[1]["rect"] == old
    app.redo()
    v = app._crop_vis()
    again = v[1]["rect"] != old
    out = os.path.join(tempfile.mkdtemp(prefix="videocut_mcrop_"), "out.mp4")
    segs = layout.active_segs(app.crop)
    exporter.export(app.path, app.info, [], out, "encode", dict(app.s), crop={"W": W0, "H": H0, "segs": segs})
    seen = []
    if os.path.isfile(out):
        for t in (5.0, 10.5, min(d - 1, 18.0)):
            im = np.asarray(fftools.frame_at(out, t, width=W0 // 2 * 2).convert("L"))
            cols = np.where(im.max(axis=0) > 40)[0]
            seen.append(int(cols[-1] - cols[0] + 1) if len(cols) else 0)
    px_ok = len(seen) == 3 and seen[1] < seen[0] * 0.8 and seen[2] > seen[1]
    print("multi crop:", three, sized, rows, "undo:", back, again, "out widths:", seen, px_ok, flush=True)
    return three and sized and rows and back and again and px_ok


def _ui_test(app, root):
    """화면 쪽 점검: 테스트 영상을 열어 목록·타임라인·끌기·재생·탐색 확인"""
    import glob
    import tempfile
    import time
    src = sorted(glob.glob(os.path.join(tempfile.gettempdir(), "videocut_test_*", "테스트 영상.mp4")),
                 key=os.path.getmtime)[-1]
    app.sound_var.set(False)

    def pump(sec):
        end = time.time() + sec
        while time.time() < end:
            root.update()
            time.sleep(0.01)

    app.add_files([src])
    end = time.time() + 120
    while app.analysis is None and time.time() < end:
        pump(0.1)
    a = app.analysis
    print("thumbs:", a.thumbs.shape, "queue:", len(app.items), flush=True)
    pump(0.3)

    # 경계 끌기: 두 번째 구간 끝을 오른쪽으로 0.5초
    app.select(1)
    pump(0.3)
    seg = app.segs[1]
    old_end = seg["end"]
    x = app._x(seg["end"])
    y = LANE_Y + LANE_H // 2
    ev = type("E", (), {})()
    ev.x, ev.y, ev.state = x, y, 0
    app._tl_press(ev)
    ev.x = app._x(old_end + 0.5)
    app._tl_motion(ev)
    app._tl_release(ev)
    print(f"drag end: {old_end} -> {app.segs[1]['end']}", flush=True)
    drag_ok = abs(app.segs[1]["end"] - (old_end + 0.5)) < 0.15
    # 탐색 한 장
    n0 = app.frames_shown
    app.show_at(5.0)
    pump(2.0)
    scrub_ok = app.frames_shown > n0
    print("scrub frames:", app.frames_shown - n0, flush=True)
    # 재생 (잘릴 부분 건너뛰기 켜고 13초부터 → 14.1~ 렉 구간 건너뜀)
    app.skip_var.set(True)
    n1 = app.frames_shown
    app.play(12.5)
    pump(3.0)
    played = app.frames_shown - n1
    t_now = app.t
    app.pause()
    print(f"play frames: {played}  t: {t_now:.2f}", flush=True)
    play_ok = played > 20 and t_now > 16.4
    for q in ("1/4", "1:1"):
        app.pq_var.set(q)
        app._opt_changed(restart=True)
        pump(1.0)
    print("ui segs:", len(app.segs), "tree:", len(app.tree.get_children()), flush=True)
    tree_ok = len(app.tree.get_children()) == 4
    # 일괄 내보내기: 두 번째 영상(H.264)을 목록에 넣고 둘 다 순서대로 저장
    src2 = os.path.join(os.path.dirname(src), "h264.mp4")
    app.add_files([src2], select=False)
    outdir = tempfile.mkdtemp(prefix="videocut_batch_")
    app.dir_var.set(outdir)
    messagebox.askyesno = lambda *a, **k: True
    app.reveal = lambda p: None
    app.export_all()
    end = time.time() + 300
    pump(0.5)
    while app.exporting and time.time() < end:
        pump(0.2)
    outs = sorted(os.listdir(outdir))
    codecs = [fftools.probe(os.path.join(outdir, f))["vcodec"] for f in outs]
    states = [it["state"] for it in app.items]
    print("batch out:", outs, codecs, states, flush=True)
    batch_ok = len(outs) == 2 and all(c == "hevc" for c in codecs) and states == ["done", "done"]
    # 일시정지 → 중지 → 이어서 내보내기 (조각 단위로 이어지는지)
    exporter.CHUNK_SEC = 3
    for it in app.items:
        it["state"] = "ready"
        it["out"] = ""
        it["pct"] = 0.0
    app.items[1]["include"] = False
    app.mode_var.set(dict(EXPORT_MODES)["encode"])
    outdir2 = tempfile.mkdtemp(prefix="videocut_resume_")
    app.dir_var.set(outdir2)
    app.export_all()
    end = time.time() + 120
    while app.items[0].get("pct", 0) < 0.4 and app.exporting and time.time() < end:
        pump(0.05)
    app.toggle_job_pause()
    pump(1.0)
    paused_ok = app.exporting and app.job.paused and app.pause_btn.cget("text") == "계속"
    app.cancel()
    end = time.time() + 30
    while app.exporting and time.time() < end:
        pump(0.1)
    it0 = app.items[0]
    saved = app.s["queue"][0]
    print("stopped:", it0["state"], round(it0.get("pct", 0), 2), saved.get("state"), it0.get("out"), flush=True)
    wroot = os.path.join(outdir2, ".videocut_work")
    for dp, dn, fn in os.walk(wroot):
        print("  work:", dp, sorted(fn), flush=True)
    stop_ok = it0["state"] == "paused" and saved.get("state") == "paused" and it0.get("pct", 0) > 0.1
    btn_ok = app.export_btn.cget("text").strip().startswith("이어서")
    app.export_all()
    first_pct = None
    end = time.time() + 300
    while app.exporting and time.time() < end:
        pump(0.05)
        if first_pct is None and it0.get("state") == "exporting" and it0.get("pct", 0) > 0:
            first_pct = it0["pct"]
    outs2 = os.listdir(outdir2)
    print("resumed from:", first_pct and round(first_pct, 2), "outs:", outs2, it0["state"], flush=True)
    resume_ok = it0["state"] == "done" and len([f for f in outs2 if f.endswith("_편집.mp4")]) == 1 and \
        not os.path.exists(os.path.join(outdir2, ".videocut_work"))
    exporter.CHUNK_SEC = 120
    # 크롭 직접 지정: 프리뷰에서 가운데 절반 영역을 그림
    app.switch_to(app.items[0]["path"])
    end = time.time() + 60
    while app.analysis is None and time.time() < end:
        pump(0.1)
    app.show_at(5.0)
    pump(1.5)
    app.toggle_crop_draw()
    pump(1.0)
    gx, gy, gw, gh = app.pv_geom
    ev = type("E", (), {})()
    ev.x, ev.y = gx + gw * 0.25, gy + gh * 0.25
    app._pv_press(ev)
    ev.x, ev.y = gx + gw * 0.75, gy + gh * 0.75
    app._pv_motion(ev)
    app._pv_release(ev)
    pump(1.0)
    app.toggle_crop_draw()
    cs = app.crop and app.crop.get("segs")
    print("manual crop:", cs, flush=True)
    W0 = app.crop["W"] if app.crop else 0
    manual_ok = bool(cs) and len(cs) == 1 and abs(cs[0]["rect"][0] - W0 * 0.25) <= W0 * 0.02 and \
        abs(cs[0]["rect"][2] - W0 * 0.5) <= W0 * 0.03 and layout.rect_at(app.crop, 5.0) is not None
    reload = layout.load(app.path, int(app.analysis.fps))
    manual_ok = manual_ok and reload and reload["segs"][0].get("manual")
    # 크롭 구간 손보기: 나누기 → 경계 끌기 → 합치기
    seg0 = app.crop["segs"][0]
    app._crop_split(seg0, 10.0)
    two = len(app.crop["segs"]) == 2
    L, R = sorted(app.crop["segs"], key=lambda g: g["start"])
    app.drag = ("cedge", 10.0, L, R)
    ev2 = type("E", (), {})()
    ev2.x, ev2.y = app._x(12.0), CROP_Y + 3
    app._tl_motion(ev2)
    app._tl_release(ev2)
    moved = abs(L["end"] - 12.0) < 0.3 and abs(R["start"] - L["end"]) < 1e-6
    saved_split = layout.load(app.path, int(app.analysis.fps))
    app._crop_merge(R, L)
    merged = len(app.crop["segs"]) == 1
    cseg_ok = two and moved and merged and saved_split and len(saved_split["segs"]) == 2
    print("crop seg edit:", two, moved, merged, flush=True)
    manual_ok = manual_ok and cseg_ok
    manual_ok = _multi_crop_test(app, pump) and manual_ok
    manual_ok = _speed_test(app) and manual_ok
    app.crop_all_off()
    manual_ok = manual_ok and layout.rect_at(app.crop, 5.0) is None
    # 변환 기록: 앞에서 내보낸 것들이 쌓였는지, 창이 그려지는지
    hist = history.load()
    app.open_log()
    pump(1.0)
    log_ok = len(hist) >= 2 and bool(app.log_win.rows) and all(os.path.isfile(history.thumb_path(h["th_out"]))
                                                               for h in hist if h.get("th_out")) \
        and hist[-1].get("out_size", 0) > 0
    print("history:", len(hist), [(h.get("src_dur"), h.get("out_dur"), h.get("th_src"), h.get("out_fmt")) for h in hist[-2:]], flush=True)
    app.log_win._close()
    pump(0.3)
    log_ok = log_ok and app.log_win.state() == "withdrawn"
    app.open_log()
    pump(0.3)
    log_ok = log_ok and app.log_win.state() == "normal"
    app.log_win._close()
    # 목록 보기·위치, 오른쪽 끌기로 타임라인 이동, 여러 개 한꺼번에 빼기
    app.set_qview("simple")
    simple_ok = app.qtree.mode == "simple"
    app.set_qview("detail")
    _shot = os.environ.get("VC_SHOT")
    if _shot:
        pump(0.5)
        for nm, w in (("queue", app.qpanel), ("preview", app.pv), ("right", app.tree), ("root", app.root)):
            print("geom-top", nm, w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height(), flush=True)
        try:
            from PIL import ImageGrab
            ImageGrab.grab().save(_shot + "_top.png")
        except Exception as ex:
            print("shot fail", ex)
    app._apply_qpos("left")
    pump(0.6)
    app.s["queue_pos"] = "left"
    app._fit_panels()
    pump(0.3)
    left_ok = str(app.outer["orient"]) == "horizontal" and app.qpanel.winfo_ismapped()
    if _shot:
        for nm, w in (("queue", app.qpanel), ("preview", app.pv), ("right", app.tree), ("root", app.root)):
            print("geom-left", nm, w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height(), flush=True)
    if _shot:
        try:
            from PIL import ImageGrab
            ImageGrab.grab().save(_shot + "_left.png")
        except Exception:
            pass
    app.s["queue_pos"] = "top"
    app._apply_qpos("top")
    pump(0.4)
    top_ok = str(app.outer["orient"]) == "vertical" and app.qpanel.winfo_ismapped()
    d = app._dur()
    app._set_view(0, d / 4)
    v_before = app.view[0]
    E = type("E", (), {})
    e1, e2 = E(), E()
    e1.x, e1.y, e2.x, e2.y = 300, 40, 150, 40
    e2.x_root = e2.y_root = 0
    app._r_press(e1)
    app._r_motion(e2)
    app._r_release(e2)
    pan_ok = app.view[0] > v_before + 0.5
    n_before = len(app.items)
    app.qtree.selection_set(app.qtree.get_children())
    pump(0.2)
    app.remove_item()
    pump(0.5)
    bulk_ok = n_before >= 2 and len(app.items) == 0 and not app.qtree.get_children()
    print("layout:", simple_ok, left_ok, top_ok, "pan:", pan_ok, "bulk:", n_before, bulk_ok, flush=True)
    log_ok = log_ok and simple_ok and left_ok and top_ok and pan_ok and bulk_ok
    # 오류 기록: 남기기 → 버튼에 표시 → 창에서 복사
    try:
        raise ValueError("점검용 오류")
    except ValueError as ex:
        errlog.write("점검", "점검용 오류입니다", path="test.mp4", exc=ex)
    pump(0.4)
    badge = "(" in app.err_btn.cget("text")
    app.open_errlog()
    pump(0.3)
    app.err_win._copy(5)
    try:
        clip = root.clipboard_get()
    except Exception:
        clip = ""
    err_ok = badge and "점검용 오류" in clip and "ValueError" in clip and "test.mp4" in clip
    app.err_win._close()
    print("errlog:", badge, err_ok, flush=True)
    log_ok = log_ok and err_ok
    log_ok = _bulk_test(app, pump) and log_ok
    log_ok = _ticket_test() and log_ok
    log_ok = _shade_test() and log_ok
    log_ok = _join_test() and log_ok
    # 복구 화면 전환
    app.show_page("fix")
    pump(0.3)
    app.show_page("edit")
    pump(0.3)
    print(f"checks drag={drag_ok} scrub={scrub_ok} play={play_ok} tree={tree_ok} batch={batch_ok} "
          f"pause={paused_ok} stop={stop_ok} btn={btn_ok} resume={resume_ok} manual_crop={manual_ok} log={log_ok}", flush=True)
    return all((drag_ok, scrub_ok, play_ok, tree_ok, batch_ok, paused_ok, stop_ok, btn_ok, resume_ok, manual_ok, log_ok))


def main():
    if "--selftest" in sys.argv:
        # 점검은 실제 설정·목록을 건드리지 않게 임시 폴더에서
        import tempfile
        tmp = tempfile.mkdtemp(prefix="videocut_cfg_")
        os.environ["APPDATA"] = tmp
        os.environ["LOCALAPPDATA"] = tmp
    errlog.VERSION = VERSION
    errlog.install_hooks()
    root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()

    def _tk_err(exc, val, tb):
        val.__traceback__ = tb
        errlog.write("화면 처리", f"{exc.__name__}: {val}", exc=val)
    root.report_callback_exception = _tk_err
    app = App(root)
    if "--updated" in sys.argv:
        threading.Thread(target=updater.cleanup_later, daemon=True).start()
        app.status(f"{VERSION} 버전으로 업데이트했습니다.")
    if "--selftest" in sys.argv:
        if "--selftest-out" in sys.argv:
            out = open(sys.argv[sys.argv.index("--selftest-out") + 1], "w", encoding="utf-8")
            sys.stdout = sys.stderr = out
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

        def test():
            try:
                import selftest
                print("ffmpeg:", fftools.FFMPEG, "ffplay:", bool(fftools.FFPLAY), flush=True)
                ok = selftest.run(lambda *a: print(*a, flush=True))
                ui = _ui_test(app, root)
                ui = repair.selftest(lambda *a: print(*a, flush=True)) and ui
                ui = layout.selftest(lambda *a: print(*a, flush=True)) and ui
                print("dnd:", bool(TkinterDnD), flush=True)
                if ok and ui:
                    print("ui ok", flush=True)
                else:
                    sys.exitcode = 1
            except Exception:
                import traceback
                traceback.print_exc()
                sys.exitcode = 1
            finally:
                app.player.stop()
                root.destroy()

        root.after(800, test)
    root.mainloop()
    if getattr(sys, "exitcode", 0):
        sys.exit(1)


if __name__ == "__main__":
    main()
