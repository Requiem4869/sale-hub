"""広報部（音楽担当）：リール用のBGMをプログラムで作る（自作曲なので著作権の心配がない）。

Instagramの楽曲ライブラリはAPIでは付けられず、自動投稿のあとに音を足すこともできないため、
動画ファイルの段階でBGMを入れる。1/2 に試作して採用した曲（ゆったりしたエレピ＋軽いビート、88BPM）。
- コード進行：Fmaj7 → Dm9 → B♭maj7 → C6 の繰り返し
- 動画の長さに合わせて作り、頭0.8秒でフェードイン、最後1.5秒でフェードアウト
- 毎回同じ音になる（乱数は固定）
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100
BPM = 88
PROG = [[53, 57, 60, 64], [50, 57, 60, 64, 65], [46, 57, 62, 65], [48, 57, 60, 64]]
ROOTS = [41, 38, 34, 36]


def _hz(midi: float) -> float:
    return 440 * 2 ** ((midi - 69) / 12)


def make_bgm(duration: float, path: Path) -> Path:
    """duration 秒のBGMを16bitステレオのWAVで path に書き出す。"""
    beat = 60 / BPM
    bar = 4 * beat
    n = int(SR * duration)
    out = np.zeros((n, 2))

    def add(start: float, length: float, freq: float, amp: float, pan: float = 0.0, kind: str = "ep") -> None:
        s = int(start * SR)
        if s >= n:
            return
        L = min(int(length * SR), n - s)
        tt = np.arange(L) / SR
        if kind == "ep":
            env = np.exp(-tt * 2.2) * (1 - np.exp(-tt * 200))
            w = (np.sin(2 * np.pi * freq * tt) + 0.35 * np.sin(4 * np.pi * freq * tt) * np.exp(-tt * 5)
                 + 0.1 * np.sin(6 * np.pi * freq * tt) * np.exp(-tt * 8))
        elif kind == "bass":
            env = np.exp(-tt * 1.5) * (1 - np.exp(-tt * 300))
            w = np.sin(2 * np.pi * freq * tt) + 0.2 * np.sin(4 * np.pi * freq * tt)
        elif kind == "kick":
            f = 50 + 90 * np.exp(-tt * 30)
            env = np.exp(-tt * 9)
            w = np.sin(2 * np.pi * np.cumsum(f) / SR)
        else:  # hat
            env = np.exp(-tt * 45)
            w = np.diff(np.random.default_rng(int(start * 1000)).standard_normal(L), prepend=0)
        sig = w * env * amp
        out[s:s + L, 0] += sig * (1 - pan)
        out[s:s + L, 1] += sig * (1 + pan)

    tm, b = 0.0, 0
    while tm < duration:
        ch, r = PROG[b % 4], ROOTS[b % 4]
        for k in (0, 2.5):
            for i, m in enumerate(ch[1:]):
                add(tm + k * beat + i * 0.012, bar, _hz(m + 12), 0.09, pan=(i - 1) * 0.3)
        add(tm, beat * 1.8, _hz(r), 0.22, kind="bass")
        add(tm + 2 * beat, beat * 1.5, _hz(r + 7), 0.16, kind="bass")
        for q in range(4):
            if q in (0, 2):
                add(tm + q * beat, 0.4, 0, 0.35, kind="kick")
            add(tm + q * beat + beat / 2, 0.1, 0, 0.05, pan=0.4, kind="hat")
        tm += bar
        b += 1

    fi, fo = min(int(0.8 * SR), n), min(int(1.5 * SR), n)
    out[:fi] *= np.linspace(0, 1, fi)[:, None]
    out[n - fo:] *= np.linspace(1, 0, fo)[:, None]
    out = out / (np.abs(out).max() or 1) * 0.5
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((out * 32767).astype("<i2").tobytes())
    return path
