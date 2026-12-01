"""오류 기록 — 문제가 생기면 여기에 쌓아 두고, 프로그램 안 '오류 기록' 창에서 복사해 채팅에 붙여 넣음
위치: %APPDATA%\\VideoCut\\오류기록.txt  (1MB 넘으면 앞부분을 잘라 뒤쪽만 남김)"""
import os
import platform
import threading
import time
import traceback

MAX_BYTES = 1_000_000
SEP = "─" * 60
_lock = threading.Lock()
_listeners = []
_recent = {}
VERSION = "?"


def log_file():
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    d = os.path.join(base, "VideoCut")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "오류기록.txt")


def write(where, msg, path=None, exc=None, detail=None):
    """where: 어디서(분석·내보내기·복구 등), msg: 한 줄 요약, path: 관련 영상, exc: 예외, detail: 긴 내용"""
    try:
        key = (where, str(msg)[:200])
        now = time.time()
        if now - _recent.get(key, 0) < 60:      # 같은 오류가 연달아 나면 1분에 한 번만
            return
        _recent[key] = now
        lines = [SEP, f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {where} — {str(msg).strip().splitlines()[0] if str(msg).strip() else ''}",
                 f"버전 {VERSION} · {platform.platform()}"]
        if path:
            lines.append(f"파일: {os.path.basename(path)}")
        body = str(msg).strip()
        if "\n" in body:
            lines.append(body)
        if detail:
            lines.append(str(detail).strip()[-4000:])
        if exc is not None:
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            lines.append(tb.strip()[-6000:])
        text = "\n".join(lines) + "\n"
        with _lock:
            p = log_file()
            with open(p, "a", encoding="utf-8") as f:
                f.write(text)
            if os.path.getsize(p) > MAX_BYTES:
                with open(p, encoding="utf-8", errors="replace") as f:
                    data = f.read()
                cut = data[-MAX_BYTES // 2:]
                k = cut.find(SEP)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(cut[k:] if k >= 0 else cut)
        for cb in list(_listeners):
            try:
                cb(where, msg)
            except Exception:
                pass
    except Exception:
        pass


def read():
    try:
        with open(log_file(), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def entries():
    """기록을 한 건씩 나눈 목록 (오래된 것 → 최근)"""
    return [SEP + e for e in read().split(SEP) if e.strip()]


def clear():
    try:
        with _lock:
            open(log_file(), "w", encoding="utf-8").close()
    except OSError:
        pass


def install_hooks():
    """처리 못 한 예외(메인·백그라운드 스레드)도 자동으로 남김"""
    import sys
    old = sys.excepthook

    def hook(t, v, tb):
        v.__traceback__ = tb
        write("처리 못 한 오류", f"{t.__name__}: {v}", exc=v)
        old(t, v, tb)
    sys.excepthook = hook

    def thook(args):
        if args.exc_type is SystemExit:
            return
        write("백그라운드 작업 오류", f"{args.exc_type.__name__}: {args.exc_value}", exc=args.exc_value)
    threading.excepthook = thook
