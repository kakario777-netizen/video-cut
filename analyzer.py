"""영상 분석 — 프레임을 작게 줄여 훑으면서 '변화량·밝기·선명도'를 기록하고,
그 기록으로 잘라낼 구간(렉 멈춤, 대기 화면, 흐림·가림, 검은 화면)을 찾음.
기록은 캐시에 저장 → 기준값만 바꿔 '다시 찾기' 하면 즉시 반영"""
import hashlib
import os
import subprocess

import numpy as np

import fftools

FEATURE_VERSION = 5
W, H = 320, 180          # 분석용 크기
PIX_THR = 10             # 이 이상 밝기가 바뀐 화소를 '변한 화소'로 셈
EDGE_THR = 22            # 이웃 화소 밝기 차이가 이 이상이면 경계
LAY_WIN = 2.0            # 화면 구성 기록 간격(초)
LAY_THR = 12             # 화면 구성용 움직임 기준 (녹화 파일의 미세한 깜빡임은 무시, 블러는 '단색 아님'으로 지킴)
FLAT_STEP = 5            # 단색 바탕 계산은 이 장수마다 한 번

KINDS = {
    "start": "시작 대기",
    "freeze": "렉·멈춤",
    "wait": "대기 화면",
    "blur": "흐림·가림",
    "blur2": "흐림 의심",
    "ticket": "티켓방",
    "shade": "알림창 가림",
    "black": "검은 화면",
    "end": "종료 화면",
    "manual": "직접 추가",
}
KIND_COLORS = {
    "start": "#8e7cc3",
    "freeze": "#e06666",
    "wait": "#f6b26b",
    "blur": "#6fa8dc",
    "blur2": "#9fc5e8",
    "ticket": "#ffb900",
    "shade": "#4dd0b1",
    "black": "#444444",
    "end": "#674ea7",
    "manual": "#93c47d",
}

DEFAULTS = {
    "analysis_fps": 5,       # 1초에 몇 장 볼지
    "use_gpu": True,         # 그래픽카드로 디코딩
    "freeze_min": 1.5,       # 이 시간 이상 멈추면 자름(초)
    "freeze_ratio": 0.3,     # 화면에서 바뀐 부분이 이 % 미만이면 '멈춤'
    "wait_len": 8.0,         # 이보다 길게 멈춘 건 '대기 화면'으로 표시(초)
    "black_luma": 18,        # 평균 밝기가 이 값 미만이면 검은 화면(0~255)
    "black_min": 1.0,        # 검은 화면 최소 길이(초)
    "blur_on": True,
    "suspect_on": True,      # 확실하지 않은 흐림도 점선으로 표시(자르지는 않음)
    "blur_ratio": 30,        # 평소 선명도의 이 % 미만이면 흐림
    "blur_min": 2.0,         # 흐림 최소 길이(초)
    "ticket_on": True,       # 티켓 쇼 초대 화면 찾기
    "shade_on": True,        # 알림창(빠른 설정) 내린 장면 찾기
    "merge_gap": 0.8,        # 잘릴 구간 사이가 이보다 짧으면 이어 붙임(초)
}


def cache_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
    d = os.path.join(base, "VideoCut", "cache")
    os.makedirs(d, exist_ok=True)
    return d


def cache_path(path, fps):
    st = os.stat(path)
    key = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}|{fps}|{W}x{H}|{FEATURE_VERSION}"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".npz")


TW, TH = 80, 45           # 타임라인 썸네일 크기


def thumb_interval(duration):
    """타임라인 썸네일 간격(초) — 최대 약 2500장"""
    return max(2.0, round(duration / 2500.0, 1))


def _decode_cmd(path, fps, mode, tiv, thumb_file):
    base = [fftools.FFMPEG, "-v", "error", "-nostdin"]
    tf = f"fps={1.0 / tiv:.6f},scale={TW}:{TH}:flags=bilinear,format=rgb24"
    sw = f"fps={fps},scale={W}:{H}:flags=bilinear"
    if mode == "cuda_scale":
        pre = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
        head = f"[0:v]fps={fps},scale_cuda={W}:{H}:format=nv12,hwdownload,format=nv12"
    elif mode == "cuda":
        pre = ["-hwaccel", "cuda"]
        head = f"[0:v]{sw}"
    elif mode == "d3d11":
        pre = ["-hwaccel", "d3d11va"]
        head = f"[0:v]{sw}"
    else:
        # cpu: 루프 필터를 건너뛰어 디코딩을 빠르게 (분석용이라 화질 영향 없음)
        pre = ["-threads", str(max(1, (os.cpu_count() or 4) - 2)), "-skip_loop_filter", "all"]
        head = f"[0:v]{sw}"
    if mode != "cuda_scale":
        head += ",format=yuv420p"   # split 앞에서 컬러 유지 (gray 로 묶이지 않게)
    graph = f"{head},split[a][b];[a]format=gray[g];[b]{tf}[c]"
    return base + pre + ["-i", path, "-filter_complex", graph,
                         "-map", "[g]", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
                         "-map", "[c]", "-f", "rawvideo", "-pix_fmt", "rgb24", "-y", thumb_file]


def _features(frames, prev):
    """frames: (n,H,W) uint8 → 특징 배열들. prev: 직전 프레임(없으면 None)"""
    f = frames.astype(np.int16)
    if prev is None:
        first = f[:1]
        prevs = np.concatenate([first, f[:-1]], axis=0)
    else:
        prevs = np.concatenate([prev.astype(np.int16)[None], f[:-1]], axis=0)
    d = np.abs(f - prevs)
    chg = (d > PIX_THR).mean(axis=(1, 2)).astype(np.float32) * 100.0   # 바뀐 화소 %
    if prev is None:
        chg[0] = 100.0
    luma = frames.mean(axis=(1, 2)).astype(np.float32)
    bright = (frames > 48).mean(axis=(1, 2)).astype(np.float32) * 100.0
    g = f.astype(np.float32)
    lap = g[:, :-2, 1:-1] + g[:, 2:, 1:-1] + g[:, 1:-1, :-2] + g[:, 1:-1, 2:] - 4 * g[:, 1:-1, 1:-1]
    sharp = lap.var(axis=(1, 2)).astype(np.float32)
    # 화면 구성(크롭)용: 줄·칸별 움직임 비율, 가로·세로 경계선 세기
    mv = d >= LAY_THR
    rowact = (mv.mean(axis=2) * 255).astype(np.uint8)
    colact = (mv.mean(axis=1) * 255).astype(np.uint8)
    vd = np.abs(f[:, 1:, :] - f[:, :-1, :]) > EDGE_THR      # 세로 방향 밝기 차 (가로 경계선)
    hd = np.abs(f[:, :, 1:] - f[:, :, :-1]) > EDGE_THR      # 가로 방향 밝기 차 (세로 경계선)
    rowedge = (vd.mean(axis=2) * 255).astype(np.uint8)     # 줄 사이 가로선 세기
    coledge = (hd.mean(axis=1) * 255).astype(np.uint8)     # 칸 사이 세로선 세기
    # 바탕이 한 가지 색인 정도 (상태바·텍스트바 = 높음, 블러 = 낮음, 글자가 있어도 바탕 기준)
    # 계산이 무거워 1초에 한 장 정도만 (5장마다)
    sub = frames[::FLAT_STEP].astype(np.int16)
    rmed = np.median(sub, axis=2, keepdims=True)
    cmed = np.median(sub, axis=1, keepdims=True)
    rowflat = ((np.abs(sub - rmed) <= 3).mean(axis=2) * 255).astype(np.uint8)
    colflat = ((np.abs(sub - cmed) <= 3).mean(axis=1) * 255).astype(np.uint8)
    return chg, luma, bright, sharp, rowact, colact, rowedge, coledge, rowflat, colflat


class Analysis:
    """특징 기록 (프레임마다 하나씩)"""

    def __init__(self, fps, chg, luma, bright, sharp, mode="", thumbs=None, tiv=2.0, lay=None):
        self.fps = float(fps)
        self.chg, self.luma, self.bright, self.sharp = chg, luma, bright, sharp
        self.mode = mode
        self.thumbs = thumbs if thumbs is not None else np.zeros((0, TH, TW, 3), np.uint8)
        self.tiv = float(tiv)
        self.lay = lay or {}         # 화면 구성 기록 (2초마다): ra, ca, re, ce
    def thumb(self, t):
        """t초에 가까운 타임라인 썸네일 (numpy HxWx3) 또는 None"""
        n = len(self.thumbs)
        if not n:
            return None
        return self.thumbs[min(n - 1, max(0, int(t / self.tiv)))]

    def __len__(self):
        return len(self.chg)

    def save(self, p):
        np.savez_compressed(p, fps=self.fps, chg=self.chg, luma=self.luma, bright=self.bright, sharp=self.sharp,
                            mode=self.mode, thumbs=self.thumbs, tiv=self.tiv,
                            **{"lay_" + k: v for k, v in self.lay.items()})

    @staticmethod
    def load(p):
        z = np.load(p)
        lay = {k[4:]: z[k] for k in z.files if k.startswith("lay_")}
        return Analysis(float(z["fps"]), z["chg"], z["luma"], z["bright"], z["sharp"], str(z["mode"]),
                        z["thumbs"], float(z["tiv"]), lay)


STALL_SEC = 45     # 이 시간 동안 장면이 하나도 안 나오면 멈춘 것으로 봄


def analyze(path, info, settings, progress=None, job=None, use_cache=True):
    """영상 전체를 훑어 Analysis 반환. progress(비율 0~1, 메시지)"""
    fps = int(settings.get("analysis_fps", 5))
    cp = cache_path(path, fps)
    if use_cache and os.path.isfile(cp):
        try:
            a = Analysis.load(cp)
            if len(a) > 0:
                return a
        except Exception:
            pass
    modes = (["cuda_scale", "cuda", "d3d11"] if settings.get("use_gpu", True) else []) + ["cpu"]
    last_err = ""
    for mode in modes:
        if last_err and progress:
            progress(0.0, f"{_mode_name(mode)} 방식으로 다시 읽는 중 (앞 방식 실패: {last_err.splitlines()[0][:60]})")
        res = _run_decode(path, info, fps, mode, progress, job)
        if job and job.cancelled:
            raise RuntimeError("취소됨")
        if isinstance(res, Analysis):
            try:
                res.save(cp)
            except Exception:
                pass
            return res
        last_err = res
        try:
            import errlog
            errlog.write("분석 — 읽기 방식 실패, 다음 방식으로", res.splitlines()[0][:200], path=path, detail=res)
        except Exception:
            pass
    raise RuntimeError("영상을 읽지 못했습니다.\n" + (last_err or "")[-600:])


def clean_temp(max_age=6 * 3600):
    """갑자기 꺼져서 남은 분석 임시 파일 정리 (지금 쓰는 것은 최근 파일이라 안 건드림)"""
    import time
    try:
        d = cache_dir()
        for fn in os.listdir(d):
            p = os.path.join(d, fn)
            if fn.startswith("_thumbs_") and time.time() - os.path.getmtime(p) > max_age:
                os.remove(p)
    except OSError:
        pass


def _run_decode(path, info, fps, mode, progress, job):
    """성공 시 Analysis, 실패 시 오류 문자열"""
    import uuid
    # 분석이 동시에 둘(화면에 띄운 영상 + 뒤에서 미리 분석) 돌 수 있으니 파일 이름을 따로
    thumb_file = os.path.join(cache_dir(), f"_thumbs_{os.getpid()}_{uuid.uuid4().hex[:8]}.raw")
    try:
        return _decode(path, info, fps, mode, progress, job, thumb_file)
    finally:
        try:
            os.remove(thumb_file)           # 실패·취소 때도 남기지 않음
        except OSError:
            pass


def _decode(path, info, fps, mode, progress, job, thumb_file):
    if job is not None and job.cancelled:   # 정보 읽는 사이에 취소됨 → 아예 시작하지 않음
        return "취소됨"
    tiv = thumb_interval(info["duration"])
    cmd = _decode_cmd(path, fps, mode, tiv, thumb_file)
    p = fftools.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         creationflags=fftools.NOWIN, bufsize=W * H * 8)
    if job is not None:
        job.proc = p
        if job.cancelled:                   # 막 띄우는 순간 취소된 경우
            p.kill()
    import threading
    err = []
    th = threading.Thread(target=lambda: err.append(p.stderr.read().decode("utf-8", "replace")), daemon=True)
    th.start()
    # 멈춤 감시: 한동안 장면이 하나도 안 나오면 이 방식은 포기하고 다음 방식으로
    import time as _time
    last = [_time.time()]
    stalled = [False]

    def _watch():
        while p.poll() is None:
            if _time.time() - last[0] > STALL_SEC:
                stalled[0] = True
                try:
                    p.kill()
                except Exception:
                    pass
                return
            _time.sleep(1.0)
    threading.Thread(target=_watch, daemon=True).start()

    fsz = W * H
    batch = 50
    buf = bytearray(fsz * batch)
    mv = memoryview(buf)
    parts = tuple([] for _ in range(10))
    prev = None
    total = max(1, int(info["duration"] * fps))
    n = 0
    while True:
        got = 0
        while got < len(buf):
            k = p.stdout.readinto(mv[got:])
            if not k:
                break
            got += k
            last[0] = _time.time()
        cnt = got // fsz
        if cnt:
            frames = np.frombuffer(bytes(buf[:cnt * fsz]), dtype=np.uint8).reshape(cnt, H, W)
            for lst, arr in zip(parts, _features(frames, prev)):
                lst.append(arr)
            prev = frames[-1].copy()
            n += cnt
            if progress:
                progress(min(1.0, n / total), f"분석 중 ({_mode_name(mode)}) {fftools.fmt_time(n / fps)} / "
                                              f"{fftools.fmt_time(info['duration'])}")
        if got < len(buf):
            break
    p.wait()
    th.join(timeout=3)
    if job and job.cancelled:
        return "취소됨"
    # 끝까지 거의 다 읽었으면 성공으로 봄. 뒷부분이 깨진 파일은 90% 이상 읽었으면 그만큼으로 씀
    # (처음부터 다른 방식으로 다시 돌면 시간이 두세 배 걸림)
    if p.returncode != 0 and n < total * (0.9 if n > fps * 60 else 0.98):
        why = "장면이 더 나오지 않아 멈춤" if stalled[0] else (err[0] if err else f"종료 코드 {p.returncode}")
        return f"[{mode}] " + why
    if n == 0:
        return f"[{mode}] 프레임을 하나도 읽지 못함"
    cat = [np.concatenate(x) for x in parts]
    lay = _window_layout(cat[4:], fps)
    cat = cat[:4]
    thumbs = None
    try:
        raw = np.fromfile(thumb_file, dtype=np.uint8)
        k = len(raw) // (TW * TH * 3)
        thumbs = raw[:k * TW * TH * 3].reshape(k, TH, TW, 3).copy()
    except Exception:
        pass
    return Analysis(fps, *cat, mode=mode, thumbs=thumbs, tiv=tiv, lay=lay)


def _window_layout(arrs, fps):
    """프레임별 기록 → 2초 묶음: 움직임은 최대값, 경계선은 중앙값"""
    names = ("ra", "ca", "re", "ce", "rf", "cf")
    win = max(1, int(round(LAY_WIN * fps)))
    nw = len(arrs[0]) // win
    if nw == 0:
        return {}
    out = {}
    for k, a in zip(names, arrs):
        if k in ("rf", "cf"):
            # 5장마다 한 장씩만 계산한 값 → 묶음마다 해당 칸 모아서 중앙값
            idx = np.arange(len(a)) * FLAT_STEP
            wi = np.minimum(idx // win, nw - 1)
            o = np.zeros((nw, a.shape[1]), np.uint8)
            for w in range(nw):
                sel = a[wi == w]
                if len(sel):
                    o[w] = np.median(sel, axis=0)
                elif w:
                    o[w] = o[w - 1]
            out[k] = o
            continue
        b = a[:nw * win].reshape(nw, win, -1)
        out[k] = b.max(axis=1) if k in ("ra", "ca") else np.median(b, axis=1).astype(np.uint8)
    return out


def _mode_name(mode):
    return {"cuda_scale": "그래픽카드", "cuda": "그래픽카드", "d3d11": "그래픽카드(D3D)", "cpu": "CPU"}.get(mode, mode)


def _runs(mask):
    """True 가 이어진 구간들 [(시작 index, 끝 index 포함)]"""
    if not len(mask):
        return []
    m = np.concatenate([[False], mask.astype(bool), [False]])
    dm = np.diff(m.astype(np.int8))
    starts = np.where(dm == 1)[0]
    ends = np.where(dm == -1)[0] - 1
    return list(zip(starts.tolist(), ends.tolist()))


def _rolling_median(x, win):
    if win <= 1 or len(x) < win:
        return x
    pad = win // 2
    xp = np.pad(x, (pad, win - 1 - pad), mode="edge")
    v = np.lib.stride_tricks.sliding_window_view(xp, win)
    return np.median(v, axis=1).astype(np.float32)


def region_blur(a, ratio=30.0, skip=None, cover=0.5):
    """영상 부분만 흐려졌는지 (2초 묶음마다 True/False, 프레임 단위로 펼침)
    흐린 화면 위의 안내창·옆 채팅 글자는 또렷해서 화면 전체 선명도로는 못 찾음 →
    평소 윤곽이 있고 움직이던 줄·칸 가운데 윤곽이 사라진 비율로 판단"""
    n = len(a)
    out = np.zeros(n, bool)
    lay = a.lay or {}
    if not all(k in lay for k in ("ra", "ca", "re", "ce")) or len(lay["re"]) < 5:
        return out
    nw = len(lay["re"])
    win = max(1, int(round(LAY_WIN * a.fps)))
    ok = np.ones(nw, bool)
    if skip is not None:                        # 검은 화면·멈춤 구간은 '평소' 계산에서 뺌
        ok = np.array([not skip[w * win:(w + 1) * win].mean() > 0.5 for w in range(nw)])
    if ok.sum() < 5:
        return out
    hit = np.zeros(nw, bool)
    for ek, ak in (("re", "ra"), ("ce", "ca")):
        e = lay[ek].astype(np.float32)
        ref = np.median(e[ok], axis=0)
        act = np.median(lay[ak][ok], axis=0)[:e.shape[1]]
        live = (ref >= 3) & (act >= 8)          # 평소 윤곽이 있고 움직이는 줄 = 영상이 지나가는 줄
        if live.mean() < 0.15:
            continue
        el, rl = e[:, live], ref[live]
        # 같은 줄에 늘 있는 채팅·메뉴 글자는 남으므로, 평소 흔들리는 폭보다 뚜렷하게 줄었는지도 봄
        mad = np.median(np.abs(el[ok] - rl), axis=0)
        gone = (el < np.maximum(rl * ratio / 100.0, 1.0)) | (rl - el >= np.maximum(3.0, 3.0 * mad))
        hit |= gone.mean(axis=1) >= cover
    hit &= ok
    for w in np.where(hit)[0]:
        out[w * win:(w + 1) * win] = True
    if hit[-1]:
        out[nw * win:] = True
    return out


def _ticket_box(th):
    return _ticket_box_at(th, 125, 60)


def _ticket_box_warm(th):
    """뒤 배경이 살색·주황 조명이라 버튼과 색이 이어져 보일 때: 더 진한 주황만 봄. 오탐이 늘 수 있어
    같은 영상에서 이미 확실히 찾은 자리와 맞을 때만 씀"""
    t = th.astype(np.int16)
    top = float(np.sort((t[..., 0] - t[..., 2]).ravel())[-12])
    if top < 140:
        return None
    for k in (0.6, 0.8):
        got = _ticket_box_at(th, max(125, top * k), max(60, top * (k - 0.15)))
        if got:
            return got
    return None


def _ticket_box_at(th, deep, pale):
    """썸네일 한 장에서 티켓 구입 버튼(주황 알약 모양) 찾기 → (위, 아래, 왼쪽, 오른쪽, 테두리 있음) 또는 None
    크기·위치는 화면마다 다르므로 색과 모양, 그 위의 주황 테두리 상자로만 판단"""
    t = th.astype(np.int16)
    r, g, b = t[..., 0], t[..., 1], t[..., 2]
    # 세로 녹화는 썸네일에서 버튼이 두세 줄뿐이라 색이 조금 옅어짐 → 밝기보다 색감(주황)으로 봄
    full = (r >= 165) & (r - b >= deep) & (g * 100 >= r * 62) & (g * 100 <= r * 86)
    if full.sum() < 10:
        return None
    warm = (r - b >= pale) & (r >= g) & (g > b)            # 글자가 섞여 어두워진 주황까지
    best = None
    for y in np.where(full.sum(axis=1) >= 8)[0]:
        for x0, x1 in _runs(full[y]):
            w = x1 - x0 + 1
            if w < 9 or w > TW * 0.92:
                continue
            c0, c1 = x0 + w // 5, x1 - w // 5 + 1        # 둥근 끝은 빼고 가운데로 위아래 범위
            inside = warm[:, c0:c1].mean(axis=1) >= 0.45
            y0 = y1 = int(y)
            while y0 > 0 and inside[y0 - 1]:
                y0 -= 1
            while y1 < TH - 1 and inside[y1 + 1]:
                y1 += 1
            h = y1 - y0 + 1
            if h > 9 or w < h * 1.6 or not 0.2 <= (x0 + x1) / 2 / TW <= 0.8:
                continue
            if full[y0:y1 + 1, c0:c1].mean() < 0.3:
                continue
            if best is None or w > best[3] - best[2] + 1:
                best = (y0, y1, int(x0), int(x1))
    if best is None:
        return None
    y0, y1, x0, x1 = best
    # 버튼 위쪽에 버튼만큼 긴 주황 가로줄(초대 상자 테두리)이 있는지: 위아래 줄보다 뚜렷하게 주황
    tint = (r - b)[:, max(0, x0 - 1):x1 + 2]
    lines = 0
    for y in range(max(2, y0 - 32), y0 - 2):
        near = np.maximum(tint[y - 2], tint[y + 2])
        if ((tint[y] - near >= 14).mean() >= 0.55):
            lines += 1
    return y0, y1, x0, x1, lines >= 1


def ticket_marks(a):
    return ticket_scan(a)[0]


def ticket_scan(a):
    """썸네일마다 (티켓 초대 화면인지, 버튼 자리). 0 아님, 1 버튼만 비슷함, 2 버튼과 상자 모두 있음"""
    n = len(a.thumbs)
    mark = np.zeros(n, np.int8)
    boxes = [_ticket_box(th) for th in a.thumbs]
    got = [b for b in boxes if b]
    if not got:
        return mark, boxes
    for i, b in enumerate(boxes):
        if b:
            mark[i] = 2 if b[4] else 1
    # 버튼만 비슷한 것은 같은 자리에 계속 있어야 인정 (움직이는 주황색 물건 제외)
    for i in np.where(mark == 1)[0]:
        same = [j for j in (i - 1, i + 1) if 0 <= j < n and boxes[j]
                and max(abs(boxes[j][k] - boxes[i][k]) for k in range(4)) <= 2]
        if not same:
            mark[i] = 0
    # 영상 대부분에 늘 떠 있으면 초대 화면이 아니라 사이트의 고정 버튼
    if (mark == 1).mean() > 0.5:
        mark[mark == 1] = 0
    known = {boxes[i][:4] for i in np.where(mark == 2)[0]}
    for i in np.where(mark == 0)[0] if known else ():
        b = _ticket_box_warm(a.thumbs[i])
        if b and any(max(abs(b[k] - q[k]) for k in range(4)) <= 2 for q in known):
            boxes[i] = b
            mark[i] = 2 if b[4] else 1
    # 화면은 그대로인데 뒤 배경색이 버튼과 섞여 몇 장 놓치는 경우: 찾은 장과 같은 자리에 같은 버튼이 있으면 이어서 인정
    for step in (1, -1):
        ref = None
        for i in (range(n) if step == 1 else range(n - 1, -1, -1)):
            if mark[i] and boxes[i]:
                ref = i
            elif ref is not None:
                if _same_button(a.thumbs[ref], a.thumbs[i], boxes[ref]):
                    mark[i] = mark[ref]
                else:
                    ref = None
    return mark, boxes


def _same_button(t0, t1, box):
    """t0 의 버튼 자리에 t1 에도 같은 버튼(색·글자 무늬)이 있는지"""
    y0, y1, x0, x1 = box[:4]
    p, q = (t[y0:y1 + 1, x0 + 1:x1].astype(np.int16) for t in (t0, t1))
    if p.size == 0:
        return False
    return float(np.abs(p - q).mean()) <= 14 and float((np.abs(p - q).max(axis=2) <= 40).mean()) >= 0.85


def ticket_runs(a, duration):
    """티켓 초대 화면 구간 [(시작, 끝, 확실함)]. 썸네일은 2초 이상 간격이라, 화면이 크게 바뀐 순간으로 경계를 맞춤"""
    mark = ticket_marks(a)
    n = len(mark)
    out = []
    for i, j in _runs(mark > 0):
        if out and i - out[-1][1] <= 2:              # 한 장 놓친 틈은 이어 봄
            out[-1][1] = j
        else:
            out.append([i, j])
    res = []
    inside = np.zeros(len(a), bool)
    for i, j in out:
        inside[max(0, int(i * a.tiv * a.fps)):int((j + 1) * a.tiv * a.fps)] = True
    usual = float(np.median(a.chg[~inside])) if (~inside).sum() > 5 * a.fps else 0.0
    for i, j in out:
        sure = bool((mark[i:j + 1] == 2).any())
        if not sure:
            # 세로 녹화는 상자 테두리가 너무 가늘어 안 보임 → 버튼이 떠 있는 동안 화면이 평소보다 훨씬 조용하면 인정
            q = a.chg[int((i + 0.6) * a.tiv * a.fps):max(1, int((j + 0.4) * a.tiv * a.fps))]
            sure = len(q) > 0 and float(np.median(q)) < usual * 0.3
        if not sure and j - i < 2:
            continue

        def edge(lo, hi, default, last):
            k0, k1 = max(1, int(lo * a.fps)), min(len(a), int(hi * a.fps) + 1)
            if k1 <= k0:
                return default
            c = a.chg[k0:k1]
            m = float(c.max())
            if m < 8.0:
                return default
            idx = np.where(c >= m * 0.6)[0]
            return (k0 + int(idx[-1] if last else idx[0])) / a.fps
        st = 0.0 if i == 0 else edge((i - 1.5) * a.tiv, (i + 0.6) * a.tiv, i * a.tiv, True)
        en = duration if j >= n - 1 else edge((j - 0.6) * a.tiv, (j + 1.5) * a.tiv, (j + 1) * a.tiv, False)
        if en - st >= 0.5:
            res.append((round(max(0.0, st), 2), round(min(duration, en), 2), sure))
    return res


def _clip(path, t0, t1, fps):
    """t0~t1 초를 썸네일 크기 장면들로 읽음. 삼성 녹화는 멈춘 화면의 장면을 건너뛰므로 fps 필터로 시간을 맞춤"""
    rc, out, _ = fftools.run([
        fftools.FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", "-i", path, "-an",
        "-vf", f"fps={fps}:start_time=0,scale={W}:{H}:flags=bilinear,scale={TW}:{TH}:flags=bilinear,format=rgb24",
        "-f", "rawvideo", "-"], timeout=180)
    k = len(out or b"") // (TW * TH * 3)
    return np.frombuffer(out[:k * TW * TH * 3], np.uint8).reshape(k, TH, TW, 3) if k else np.zeros((0, TH, TW, 3), np.uint8)


EDGE_FPS = 10
EDGE_HOLE = 1.5            # 버튼이 이만큼 안 보였다 다시 보이는 건 같은 화면으로 봄(초)


def ticket_exact(path, a, duration, job=None, progress=None):
    """ticket_runs 의 시작·끝을 실제 영상에서 버튼이 나타나고 사라지는 순간으로 맞춤 (0.1초 단위)"""
    runs = ticket_runs(a, duration)
    if not runs:
        return []
    mark, boxes = ticket_scan(a)
    span = max(6.0, 2.5 * a.tiv)

    def seen(th, ref, box):
        b = _ticket_box(th) or _ticket_box_warm(th)
        return bool(b and max(abs(b[k] - box[k]) for k in range(4)) <= 2) or _same_button(ref, th, box)

    def walk(t, way, ref, box):
        """버튼이 보이는 t 에서 way 방향으로 따라가 사라지는 순간. 영상에서 확인이 안 되면 None"""
        last = None
        for _ in range(40):
            t0, t1 = (max(0.0, t - 1), min(duration, t + span)) if way > 0 else (max(0.0, t - span), min(duration, t + 1))
            if job is not None and job.cancelled:
                raise RuntimeError("취소됨")
            fr = _clip(path, t0, t1, EDGE_FPS)
            hit = np.array([seen(f, ref, box) for f in fr], bool)
            ts = t0 + np.arange(len(hit)) / EDGE_FPS
            if last is None:
                if not hit.any():
                    return None
                last = float(ts[hit][np.argmin(np.abs(ts[hit] - t))])        # t 와 가장 가까운 보이는 순간
            for x in (ts[hit] if way > 0 else ts[hit][::-1]):
                if 0 <= (x - last) * way <= EDGE_HOLE:
                    last = float(x)
            if (way > 0 and (t1 >= duration or t1 - last > EDGE_HOLE)) or (way < 0 and (t0 <= 0 or last - t0 > EDGE_HOLE)):
                break
            t = last
        if way > 0:
            return duration if duration - last <= 0.3 else last + 1.0 / EDGE_FPS
        return 0.0 if last <= 0.15 else last
    out = []
    for q, (st, en, sure) in enumerate(runs):
        if progress:
            progress(q / len(runs), f"티켓방 시작·끝 맞추는 중 {q + 1}/{len(runs)}")
        if out and en <= out[-1][1]:
            continue
        idx = [i for i in range(len(mark)) if mark[i] and st - 2 * a.tiv <= i * a.tiv <= en + a.tiv]
        withbox = [i for i in idx if boxes[i]]
        if withbox:
            ref = max(withbox, key=lambda i: (mark[i], -abs(i * a.tiv - (st + en) / 2)))
            s1 = walk(min(max(idx[0] * a.tiv, st), en), -1, a.thumbs[ref], boxes[ref])
            e1 = walk(max(min(idx[-1] * a.tiv, en), st), 1, a.thumbs[ref], boxes[ref])
            if s1 is not None and e1 is not None and e1 > s1:
                st, en = s1, e1
        if out and st <= out[-1][1]:
            out[-1] = (out[-1][0], max(en, out[-1][1]), out[-1][2] or sure)
        else:
            out.append((round(st, 2), round(en, 2), sure))
    return out


def add_tickets(segs, a, duration, runs=None):
    """이미 있는 구간 목록에 티켓 화면을 더함 (직접 고친 구간은 건드리지 않음). 새로 더한 개수를 돌려줌"""
    n = 0
    for st, en, sure in (ticket_runs(a, duration) if runs is None else runs):
        got = sum(max(0.0, min(en, g["end"]) - max(st, g["start"])) for g in segs if g.get("cut"))
        if got >= (en - st) * 0.9:
            continue
        # 이 화면 안에 통째로 든 자동 구간(짧은 멈춤·흐림 의심)은 티켓방 하나로 합침
        segs[:] = [g for g in segs if not (g.get("auto", True) and g["start"] >= st - 0.6 and g["end"] <= en + 0.6)]
        segs.append({"start": st, "end": en, "kind": "ticket", "cut": sure, "auto": True})
        n += 1
    segs.sort(key=lambda g: g["start"])
    join_tickets(segs, a.tiv)
    return n


TICKET_JOIN = 10.0         # 티켓방 조각 사이가 이보다 짧으면 한 화면으로 봄(초)


def join_tickets(segs, tiv=2.0):
    """초대 화면이 떠 있는 동안 버튼이 잠깐 안 보이면(불러오는 중·가려짐) 티켓방이 여러 조각으로 나뉨 → 하나로 이음.
    직접 고친 구간이나 살려 둔 구간이 사이에 있으면 잇지 않음. 이은 횟수를 돌려줌"""
    lim = max(TICKET_JOIN, 5 * tiv)

    def mine(g):
        return g.get("kind") == "ticket" and g.get("cut") and g.get("auto", True)
    n = 0
    prev = None
    for g in sorted((g for g in segs if mine(g)), key=lambda g: g["start"]):
        if prev is not None and g["start"] - prev["end"] <= lim and not any(
                x["end"] > prev["end"] and x["start"] < g["start"] and x is not prev and x is not g
                and (not x.get("auto", True) or (not x.get("cut") and x.get("kind") != "blur2")) for x in segs):
            prev["end"] = max(prev["end"], g["end"])
            segs[:] = [x for x in segs if x is not g]
            n += 1
        else:
            prev = g
    # 티켓방에 덮인 자동 구간은 지우고, '흐림 의심'은 겹친 만큼만 줄임
    for t in [g for g in segs if mine(g)]:
        out = []
        for x in segs:
            if x is t or not x.get("auto", True) or x["end"] <= t["start"] or x["start"] >= t["end"]:
                out.append(x)
            elif x["start"] >= t["start"] and x["end"] <= t["end"]:
                continue
            elif x.get("kind") == "blur2" and not x.get("cut"):
                if t["end"] - x["start"] > 0 and x["end"] > t["end"]:
                    if t["start"] - x["start"] >= SUSPECT_MIN:
                        out.append({**x, "end": t["start"]})
                    x["start"] = t["end"]
                else:
                    x["end"] = t["start"]
                if x["end"] - x["start"] >= SUSPECT_MIN:
                    out.append(x)
            else:
                out.append(x)
        segs[:] = out
    segs.sort(key=lambda g: g["start"])
    return n


def mend_tickets(segs, a, duration, runs=None):
    """예전 버전이 조각내 저장한 티켓방을 지금 기준의 한 구간으로 맞춤. 고친 구간이 닿아 있으면 그대로 두고,
    겹치는 티켓방이 없는 곳은 사용자가 지웠을 수 있어 새로 만들지 않음. 바뀐 화면 수를 돌려줌"""
    n = 0
    for st, en, sure in (ticket_runs(a, duration) if runs is None else runs):
        hit = [g for g in segs if g["end"] > st and g["start"] < en]
        old = [g for g in hit if g.get("kind") == "ticket" and g.get("cut") and g.get("auto", True)]
        if not sure or not old or any(not g.get("auto", True) or (not g.get("cut") and g.get("kind") != "blur2")
                                      for g in hit):
            continue
        s0, e0 = st, en
        if len(old) == 1 and abs(old[0]["start"] - s0) < 0.15 and abs(e0 - old[0]["end"]) < 0.15:
            continue
        segs[:] = [g for g in segs if not any(g is o for o in old)]
        segs.append({**old[0], "start": s0, "end": e0})
        n += 1
    segs.sort(key=lambda g: g["start"])
    return n + join_tickets(segs, a.tiv)


def detect(a, duration, s, tickets=None):
    """특징 기록 → 잘라낼 구간 목록 [{start,end,kind,cut,auto}]"""
    s = {**DEFAULTS, **(s or {})}
    fps = a.fps
    n = len(a)
    if n == 0:
        return []
    label = np.zeros(n, dtype=np.int8)        # 0 없음, 1 멈춤, 2 검은, 3 흐림
    black = (a.luma < float(s["black_luma"])) & (a.bright < 0.5)
    frozen = a.chg < float(s["freeze_ratio"])

    # 흐림: 평소(검은 화면·멈춤 아닌 장면) 선명도의 중앙값과 비교
    if s.get("blur_on", True):
        sharp = _rolling_median(a.sharp, max(1, int(round(fps))))
        normal = sharp[~black & ~frozen]
        if len(normal) > fps * 5:
            ref = float(np.median(normal))
            blur = (sharp < ref * float(s["blur_ratio"]) / 100.0) & ~black
            for i, j in _runs(blur):
                if (j - i + 1) / fps >= float(s["blur_min"]):
                    label[i:j + 1] = 3
    for i, j in _runs(frozen):
        if (j - i + 1) / fps >= float(s["freeze_min"]):
            label[i:j + 1] = 1
    for i, j in _runs(black):
        if (j - i + 1) / fps >= float(s["black_min"]):
            label[i:j + 1] = 2

    # 잘릴 구간 사이 짧은 틈은 메움
    gap = float(s["merge_gap"]) * fps
    cut_runs = _runs(label > 0)
    for (i1, j1), (i2, j2) in zip(cut_runs, cut_runs[1:]):
        if i2 - j1 - 1 < gap:
            label[j1 + 1:i2] = label[j1]

    segs = []
    i = 0
    while i < n:
        if label[i] == 0:
            i += 1
            continue
        j = i
        while j + 1 < n and label[j + 1] == label[i]:
            j += 1
        kind = {1: "freeze", 2: "black", 3: "blur"}[int(label[i])]
        st = max(0.0, (i - 0.5) / fps)
        en = duration if j >= n - 1 else min(duration, (j + 0.5) / fps)
        if kind == "freeze" and en - st >= float(s["wait_len"]):
            kind = "wait"
        segs.append({"start": round(st, 2), "end": round(en, 2), "kind": kind, "cut": True, "auto": True})
        i = j + 1
    if segs:
        if segs[0]["start"] <= 0.5 / fps + 0.01 and segs[0]["kind"] in ("freeze", "wait", "blur"):
            segs[0]["start"] = 0.0
            segs[0]["kind"] = "start"
        if segs[-1]["end"] >= duration - 0.01 and segs[-1]["kind"] in ("black", "freeze", "wait"):
            segs[-1]["kind"] = "end"
    # 안내창·채팅이 또렷한 흐림 화면: 확실하지 않으니 표시만 하고 기본은 '살림' (직접 자르기를 눌러야 잘림)
    if s.get("blur_on", True) and s.get("suspect_on", True):
        sus = region_blur(a, float(s["blur_ratio"]), black | frozen)
        win = int(round(LAY_WIN * fps))
        for (_, j1), (i2, _) in zip(_runs(sus), _runs(sus)[1:]):
            if i2 - j1 - 1 <= win:
                sus[j1 + 1:i2] = True
        sus &= label == 0
        for i, j in _runs(sus):
            if (j - i + 1) / fps >= SUSPECT_MIN:
                segs.append({"start": round(i / fps, 2), "end": round(min(duration, (j + 1) / fps), 2),
                             "kind": "blur2", "cut": False, "auto": True})
        segs.sort(key=lambda g: g["start"])
    if s.get("ticket_on", True):
        add_tickets(segs, a, duration, tickets)
    return segs


SUSPECT_MIN = 20.0         # '흐림 의심' 최소 길이(초)


def keep_ranges(segs, duration, min_keep=0.3):
    """잘라낼 구간들의 나머지 = 남길 구간 [(시작, 끝)]"""
    cuts = sorted((max(0.0, s["start"]), min(duration, s["end"])) for s in segs if s.get("cut"))
    keeps = []
    t = 0.0
    for a, b in cuts:
        if a > t:
            keeps.append((t, a))
        t = max(t, b)
    if t < duration:
        keeps.append((t, duration))
    return [(a, b) for a, b in keeps if b - a >= min_keep]
