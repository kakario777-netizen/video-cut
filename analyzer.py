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
    "blur_ratio": 30,        # 평소 선명도의 이 % 미만이면 흐림
    "blur_min": 2.0,         # 흐림 최소 길이(초)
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
        pre = ["-threads", "0", "-skip_loop_filter", "all"]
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


def detect(a, duration, s):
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
    if s.get("blur_on", True):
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
    return segs


SUSPECT_MIN = 8.0          # '흐림 의심' 최소 길이(초)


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
