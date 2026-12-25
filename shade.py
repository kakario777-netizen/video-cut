"""알림창(빠른 설정) 내린 장면 찾기 — 와이파이·블루투스 같은 동그란 버튼이 같은 간격으로 한 줄에 늘어선 모양으로 판단.
바로 아래 밝기 조절 막대까지 있어야 인정함. 버튼 색(테마)·알림 내용·화면 비율은 매번 다르므로 쓰지 않음"""
import numpy as np
from PIL import Image

BASE_W = 480


def view_width(W, H):
    """판별에 쓸 가로 크기. 가로로 긴 화면은 알림창이 가운데 좁게 떠서 버튼이 작으므로 더 크게 봄"""
    return BASE_W if W < H * 1.4 else 800


def _slider_below(pk, gx, gy, yy, x0, x1, d):
    """버튼 줄 바로 아래에, 첫 버튼 왼쪽 끝부터 마지막 버튼 오른쪽 끝까지 딱 맞는 밝기 조절 막대가 있는지.
    동그란 아이콘 줄이나 일반 장면의 무늬는 여기서 걸러짐"""
    h, w = gx.shape
    e = max(4, int(d * 0.6))
    xs = slice(x0 + e, x1 - e)
    if x1 - x0 < 4 * e:
        return False
    cov = (gy[:, xs] >= 5).mean(axis=1)                 # 가로로 길게 이어진 경계
    cov[1:-1] = np.maximum(cov[1:-1], np.maximum(cov[:-2], cov[2:]))
    for t in range(int(yy + d * 0.6), min(h - 4, int(yy + d * 1.4) + 1)):
        if cov[t] < 0.8:
            continue
        for b in range(int(t + d * 0.7), min(h - 2, int(t + d * 1.35) + 1)):
            if cov[b] < 0.8:
                continue
            m = (t + b) // 2
            left = pk[m, max(0, x0 - 3):x0 + 4].max()
            right = pk[m, x1 - 3:min(w, x1 + 4)].max()
            inside = (gx[m, xs] <= 5).mean()
            # 버튼 줄과 막대 사이는 흐린 배경
            g = int((yy + d / 2 + t) / 2)
            if left >= 6 and right >= 6 and inside >= 0.75 and (gx[g, xs] <= 6).mean() >= 0.85:
                return True
    return False


def is_shade(im):
    """장면 한 장(PIL)에 빠른 설정 버튼 줄이 보이는지 → 점수(0이면 아님)"""
    W0, H0 = im.size
    w = view_width(W0, H0)
    span = 0.45 if w == BASE_W else 0.28       # 첫 버튼~끝 버튼 최소 폭
    h = max(60, int(round(H0 * w / W0)))
    a = np.asarray(im.convert("RGB").resize((w, h), Image.BILINEAR), np.float32)
    gx = np.zeros((h, w), np.float32)
    gx[:, 1:-1] = np.abs(a[:, 2:] - a[:, :-2]).max(axis=2)          # 가로 방향 밝기·색 변화
    gy = np.zeros((h, w), np.float32)
    gy[1:-1] = np.abs(a[2:] - a[:-2]).max(axis=2)
    # 좌우로 한 칸 어긋나도 잡히게
    pk = gx.copy()
    pk[:, 1:] = np.maximum(pk[:, 1:], gx[:, :-1])
    pk[:, :-1] = np.maximum(pk[:, :-1], gx[:, 1:])
    cum = np.concatenate([np.zeros((h, 1), np.float32), np.cumsum(gx, axis=1)], axis=1)
    best = 0.0
    ys = np.arange(int(h * 0.02) + 8, min(h - 10, int(h * 0.75)), 2)
    ys = ys[(gx[ys] <= 5).mean(axis=1) > 0.3] if len(ys) else ys
    cs = np.arange(w / 2 - 14, w / 2 + 14.1, 2)
    for n in (6, 5, 4):
        k = np.arange(n) - (n - 1) / 2
        for d in range(18, 74, 2):
            r = d / 2
            y = ys[(ys > r * 1.3) & (ys < h - r * 1.3)]
            if not len(y):
                continue
            pmax = (w - 6 - d) / (n - 1)
            pmin = max(d * 1.12, w * span / (n - 1))
            if pmax <= pmin:
                continue
            ps = np.arange(pmin, pmax, 1.5)
            c, p = np.meshgrid(cs, ps, indexing="ij")
            ctr = c.ravel()[:, None] + p.ravel()[:, None] * k         # (조합, n) 버튼 중심
            good = (ctr[:, 0] - r >= 2) & (ctr[:, -1] + r < w - 2)
            ctr, pp = ctr[good], p.ravel()[good]
            if not len(ctr):
                continue
            L, R = np.rint(ctr - r).astype(int), np.rint(ctr + r).astype(int)
            weak = np.full((len(y), len(ctr)), 255, np.float32)
            rows = pk[y]
            for b in range(n):                                        # 버튼마다 양쪽 테두리가 다 있어야 함
                np.minimum(weak, rows[:, L[:, b]], out=weak)
                np.minimum(weak, rows[:, R[:, b]], out=weak)
            yi, ci = np.nonzero(weak >= 7)
            if not len(yi):
                continue
            sc = weak[yi, ci]

            def keep(m):
                return yi[m], ci[m], sc[m]
            # 버튼 줄 바로 위는 흐린 배경이라 처음부터 끝까지 매끈함 (바둑판·줄무늬 제외)
            yy, l, rr = y[yi], L[ci], R[ci]
            ab = np.maximum(0, np.rint(yy - r * 1.3).astype(int))
            yi, ci, sc = keep((cum[ab, rr[:, -1]] - cum[ab, l[:, 0]]) / np.maximum(1, rr[:, -1] - l[:, 0]) <= 5)
            # 버튼 사이도 매끈함
            yy, l, rr = y[yi][:, None], L[ci], R[ci]
            g0, g1 = rr[:, :-1] + 3, l[:, 1:] - 3
            gap = np.where(g1 > g0, (cum[yy, np.maximum(g1, g0)] - cum[yy, g0]) / np.maximum(1, g1 - g0), 0)
            yi, ci, sc = keep(gap.max(axis=1) <= 5) if len(yi) else (yi, ci, sc)
            if not len(yi):
                continue
            # 동그라미: 가장 위·아래 높이에서는 같은 자리에 테두리가 없음
            yy, l, rr = y[yi][:, None], L[ci], R[ci]
            up, dn = np.rint(yy - r * 1.15).astype(int), np.rint(yy + r * 1.15).astype(int)
            ed = np.concatenate([gx[up, l], gx[up, rr], gx[dn, l], gx[dn, rr]], axis=1)
            # 중간 높이(0.7r)에서는 폭이 0.71배
            ql, qr = np.rint(ctr[ci] - r * .714).astype(int), np.rint(ctr[ci] + r * .714).astype(int)
            q = np.zeros(len(yi))
            for t in (np.rint(yy - r * .7).astype(int), np.rint(yy + r * .7).astype(int)):
                q += (np.minimum(pk[t, ql], pk[t, qr]) >= 6).mean(axis=1) / 2
            ok = (np.median(ed, axis=1) <= 5) & ((ed > 9).mean(axis=1) <= 0.25) & (q >= 0.7)
            for o in np.where(ok)[0][np.argsort(-(sc[ok] * q[ok]))][:12]:
                if _slider_below(pk, gx, gy, int(y[yi[o]]), int(L[ci[o], 0]), int(R[ci[o], -1]), d):
                    best = max(best, float(sc[o] * q[o]) * n)
                    break
        if best:
            break
    return best


# ---- 영상에서 찾기 ----
MAX_LOOK = 150          # 영상 하나에서 들여다볼 장면 수 한도
FIND_FPS = 5


def _candidates(a):
    """화면이 확 바뀐 뒤 곧바로 조용해진 순간들 [(바뀌기 시작, 바뀜 끝)] (장 번호). 알림창을 내리면 늘 이렇게 됨"""
    c = np.asarray(a.chg, np.float32)
    n = len(c)
    out = []
    i = 1
    while i < n:
        if c[i] < 30:
            i += 1
            continue
        j = i
        while j + 1 < n and c[j + 1] >= max(15.0, 0.3 * c[i:j + 1].max()) and j - i < 3 * a.fps:
            j += 1
        after = c[j + 1:j + 1 + max(3, int(a.fps))]
        pk = float(c[i:j + 1].max())
        if len(after) and float(np.median(after)) < pk * 0.6:
            out.append((pk - float(np.median(after)), i, j))
        i = j + 1
    out.sort(reverse=True)
    return sorted((i, j) for _, i, j in out[:MAX_LOOK])


def find(path, info, a, job=None, progress=None):
    """알림창을 내린 구간 [(시작초, 끝초)]"""
    import fftools
    dur = info["duration"]
    fps = a.fps
    c = np.asarray(a.chg, np.float32)
    n = len(c)
    cache = {}

    def look(t):
        k = round(t * 5)
        if k not in cache:
            if job is not None and job.cancelled:
                raise RuntimeError("취소됨")
            im = fftools.frame_at(path, min(k / 5, max(0.0, dur - 0.1)), width=wid)
            cache[k] = bool(im is not None and is_shade(im) > 0)
        return cache[k]
    probe = fftools.frame_at(path, min(1.0, dur / 2), width=BASE_W)
    wid = BASE_W if probe is None else view_width(*probe.size)
    cand = _candidates(a)
    res = []
    for q, (i, j) in enumerate(cand):
        if progress:
            progress(q / max(1, len(cand)), f"알림창 가림 확인 중 {q + 1}/{len(cand)}")
        t0 = (j + 1) / fps + 0.2
        if t0 >= dur or (res and t0 <= res[-1][1]):
            continue
        hit = next((t for t in (t0, t0 + 0.6) if t < dur and look(t)), None)
        if hit is None:
            continue
        # 내리기 직전에는 없어야 함 (늘 떠 있는 화면 요소 제외)
        if i > fps and look(max(0.0, (i - 1) / fps - 0.6)) and look(max(0.0, (i - 1) / fps - 1.4)):
            continue
        # 뒤로: 1초씩 넓히다가 안 보이면 0.2초 단위로 좁힘
        lo, step = hit, 1.0
        while lo + step < dur and (look(lo + step) or look(lo + step + 0.4)):
            lo += step
        hi = min(dur, lo + step)
        while hi - lo > 0.25:
            m = (lo + hi) / 2
            if look(m):
                lo = m
            else:
                hi = m
        # 올라가는 움직임까지 포함
        k = min(n - 1, int(hi * fps))
        top = min(n - 1, k + max(1, int(fps * 0.5)))
        while k < top and c[k:k + 2].max() >= 20:
            k += 1
        en = dur if hi >= dur - 0.3 else min(dur, k / fps + 0.1)
        st = max(0.0, (i - 1) / fps)
        res.append((round(st, 2), round(max(en, hi), 2)))
    return res


def add(segs, runs):
    """이미 있는 구간 목록에 알림창 구간을 더함 (직접 고친 구간은 그대로). 새로 더한 개수"""
    n = 0
    for st, en in runs:
        got = sum(max(0.0, min(en, g["end"]) - max(st, g["start"])) for g in segs if g.get("cut"))
        if got >= (en - st) * 0.9:
            continue
        segs[:] = [g for g in segs if not (g.get("auto", True) and g["start"] >= st - 0.6 and g["end"] <= en + 0.6)]
        segs.append({"start": st, "end": en, "kind": "shade", "cut": True, "auto": True})
        n += 1
    segs.sort(key=lambda g: g["start"])
    return n
