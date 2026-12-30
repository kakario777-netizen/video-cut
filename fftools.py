"""FFmpeg 도구 모음 — 위치 찾기, 영상 정보, 키프레임, 장면 한 장 뽑기, 진행률 실행"""
import json
import os
import shutil
import subprocess
import sys
import threading

NOWIN = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


LOWER = 0x4000 if sys.platform == "win32" else 0      # 우선순위 낮춤: 분석·인코딩 중에도 PC 와 화면이 버벅이지 않게


def popen(*a, fast=False, **k):
    """subprocess.Popen + 메모리가 잠깐 모자라 실행이 안 될 때(WinError 8·1455) 정리 후 몇 번 다시 시도"""
    import gc
    import time
    if LOWER and not fast:
        k["creationflags"] = k.get("creationflags", 0) | LOWER
    for i in range(4):
        try:
            return subprocess.Popen(*a, **k)
        except OSError as e:
            if getattr(e, "winerror", None) not in (8, 1455) or i == 3:
                if getattr(e, "winerror", None) in (8, 1455):
                    try:
                        import errlog
                        errlog.write("메모리 부족으로 실행 실패", str(e), detail=errlog.mem_info())
                    except Exception:
                        pass
                raise
            gc.collect()
            time.sleep(2 + i * 2)
EXE = ".exe" if sys.platform == "win32" else ""


def app_dir():
    # Nuitka 로 묶이면 sys.argv[0] 이 실제 exe 위치
    if "__compiled__" in globals() or getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.argv[0]))
    return os.path.dirname(os.path.abspath(__file__))


def _find(name):
    base = app_dir()
    for d in (os.path.join(base, "ffmpeg", "bin"), os.path.join(base, "ffmpeg"), base):
        p = os.path.join(d, name + EXE)
        if os.path.isfile(p):
            return p
    return shutil.which(name)


FFMPEG = _find("ffmpeg")
FFPROBE = _find("ffprobe")
FFPLAY = _find("ffplay")


def available():
    return bool(FFMPEG and FFPROBE)


def run(args, timeout=None, fast=False):
    """짧은 명령 실행 → (returncode, stdout bytes, stderr text)"""
    p = popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=NOWIN,
              fast=fast)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise
    return p.returncode, out, err.decode("utf-8", "replace")


def _ratio(s):
    try:
        a, b = s.split("/")
        return float(a) / float(b) if float(b) else 0.0
    except Exception:
        try:
            return float(s)
        except Exception:
            return 0.0


_probe_sem = threading.Semaphore(3)      # 정보 읽기는 한 번에 3개까지만
_probe_memo = {}


def probe(path):
    """영상 정보 (같은 파일을 연달아 물으면 기억해 둔 값) — 내용은 _probe 참고"""
    def key():
        st = os.stat(path)
        return os.path.abspath(path), st.st_size, st.st_mtime_ns
    with _probe_sem:
        try:
            k = key()
        except OSError:
            k = None
        if k in _probe_memo:
            return dict(_probe_memo[k])
        d = _probe(path)
        if k:
            if len(_probe_memo) > 1000:
                _probe_memo.clear()
            _probe_memo[k] = dict(d)
        return d


def _probe(path):
    """영상 정보: duration, vcodec, width, height, fps, pix_fmt, ten_bit, has_audio, acodec"""
    cmd = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    try:
        rc, out, err = run(cmd, timeout=60)
    except subprocess.TimeoutExpired:
        # 잠자던 외장 하드가 깨어나는 중이거나 아주 큰 파일 — 한 번 더 길게 기다림
        try:
            rc, out, err = run(cmd, timeout=240)
        except subprocess.TimeoutExpired:
            raise RuntimeError("영상 정보를 읽는 데 너무 오래 걸립니다 (5분).\n"
                               "느린 외장·네트워크 드라이브이거나 다른 프로그램이 아직 쓰고 있는 파일일 수 있습니다.")
    if rc != 0:
        raise RuntimeError("영상 정보를 읽지 못했습니다.\n" + err[-500:])
    d = json.loads(out.decode("utf-8", "replace"))
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v:
        raise RuntimeError("영상 트랙이 없는 파일입니다.")
    dur = float(d.get("format", {}).get("duration") or v.get("duration") or 0)
    pix = v.get("pix_fmt", "")
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                rot = int(float(sd["rotation"]))
            except ValueError:
                pass
    if not rot:
        try:
            rot = int(float((v.get("tags") or {}).get("rotate", 0)))
        except ValueError:
            rot = 0
    w0, h0 = int(v.get("width") or 0), int(v.get("height") or 0)
    dw, dh = (h0, w0) if abs(rot) % 180 == 90 else (w0, h0)
    return {
        "disp_w": dw,
        "disp_h": dh,
        "rotation": rot,
        "path": path,
        "duration": dur,
        "vcodec": v.get("codec_name", ""),
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": _ratio(v.get("avg_frame_rate", "0/1")) or _ratio(v.get("r_frame_rate", "0/1")),
        "fps_str": v.get("avg_frame_rate") if _ratio(v.get("avg_frame_rate", "0/1")) else v.get("r_frame_rate", "30/1"),
        "pix_fmt": pix,
        "ten_bit": "10" in pix or "12" in pix,
        "has_audio": a is not None,
        "acodec": a.get("codec_name", "") if a else "",
        "start": float(v.get("start_time") or 0),
        "fmt_start": float(d.get("format", {}).get("start_time") or 0),
        "size": int(d.get("format", {}).get("size") or 0),
    }


def keyframes(path):
    """키프레임 시각 목록(초). 패킷 표시만 읽으므로 디코딩 없이 빠름"""
    p = popen([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "packet=pts_time,flags", "-of", "csv=p=0", path],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=NOWIN)
    kf = []
    for line in p.stdout:
        line = line.decode("ascii", "ignore").strip()
        if not line:
            continue
        parts = line.split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                kf.append(float(parts[0]))
            except ValueError:
                pass
    p.wait()
    kf.sort()
    return kf


def frame_at(path, t, width=320):
    """t초 장면 한 장 → PIL 이미지 (실패 시 None)"""
    from io import BytesIO
    from PIL import Image
    t = max(0.0, t)
    rc, out, _ = run([FFMPEG, "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                      "-vf", f"scale={width}:-2", "-f", "image2pipe", "-vcodec", "png", "-"], timeout=30)
    if rc != 0 or not out:
        return None
    try:
        return Image.open(BytesIO(out)).convert("RGB")
    except Exception:
        return None


def play(path, start, dur=None, title="미리보기"):
    """ffplay 로 구간 재생 (창 따로 뜸)"""
    if not FFPLAY:
        raise RuntimeError("ffplay 가 없어 재생할 수 없습니다.")
    args = [FFPLAY, "-hide_banner", "-loglevel", "error", "-autoexit", "-window_title", title,
            "-x", "960", "-y", "540", "-ss", f"{max(0.0, start):.3f}"]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    args.append(path)
    return popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=NOWIN)


class Job:
    """오래 걸리는 ffmpeg 실행 — 진행률(초) 콜백, 취소 가능"""

    def __init__(self):
        self.proc = None
        self.cancelled = False
        self.paused = False

    def cancel(self):
        self.cancelled = True
        if self.paused:
            self.resume()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.kill()
            except Exception:
                pass

    def _signal(self, stop):
        p = self.proc
        if not p or p.poll() is not None:
            return
        try:
            if sys.platform == "win32":
                import ctypes
                fn = ctypes.windll.ntdll.NtSuspendProcess if stop else ctypes.windll.ntdll.NtResumeProcess
                fn(int(p._handle))
            else:
                import signal
                os.kill(p.pid, signal.SIGSTOP if stop else signal.SIGCONT)
        except Exception:
            pass

    def pause(self):
        """실행 중인 ffmpeg 를 그 자리에서 얼림 (손실 없음)"""
        self.paused = True
        self._signal(True)

    def resume(self):
        self.paused = False
        self._signal(False)

    def wait_if_paused(self):
        import time
        while self.paused and not self.cancelled:
            time.sleep(0.2)

    def run(self, args, on_time=None):
        """args 는 ffmpeg 뒤의 인자. 반환: (returncode, stderr 끝부분)"""
        self.wait_if_paused()
        if self.cancelled:
            return -1, "취소됨"
        full = [FFMPEG, "-hide_banner", "-nostdin", "-progress", "pipe:1", "-nostats"] + args
        self.proc = popen(full, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     creationflags=NOWIN)
        if self.cancelled:          # 띄우는 순간 취소된 경우
            self.proc.kill()
        elif self.paused:
            self._signal(True)
        tail = []

        def read_err():
            for line in self.proc.stderr:
                tail.append(line.decode("utf-8", "replace"))
                if len(tail) > 40:
                    del tail[:20]

        th = threading.Thread(target=read_err, daemon=True)
        th.start()
        for line in self.proc.stdout:
            line = line.decode("ascii", "ignore").strip()
            if on_time and line.startswith("out_time_us="):
                try:
                    on_time(int(line.split("=", 1)[1]) / 1e6)
                except ValueError:
                    pass
        self.proc.wait()
        th.join(timeout=2)
        return self.proc.returncode, "".join(tail[-15:])


def fmt_time(t, ms=False):
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    if ms:
        return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}"
    return f"{h}:{m:02d}:{int(s):02d}" if h else f"{m:02d}:{int(s):02d}"


def parse_time(s):
    """'1:02:03.5' / '02:03' / '123.4' → 초"""
    s = s.strip()
    if not s:
        raise ValueError("빈 시간")
    parts = s.split(":")
    t = 0.0
    for p in parts:
        t = t * 60 + float(p)
    return t
