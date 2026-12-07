"""Synthesizes the promo soundtrack (music bed + sound effects) aligned to the video frames.

Pure numpy, no samples: python3 promo/scripts/soundtrack.py promo/video/public/soundtrack.wav
The frame numbers below follow promo/video/src/timeline.ts (120 bpm = one beat every 15 frames).
"""
import sys, wave
import numpy as np

SR, FPS = 44100, 30
N_FEATURES = 17  # promo/video/src/scenes/features.ts
rng = np.random.default_rng(7)
t_of = lambda f: f / FPS
idx = lambda sec: int(sec * SR)

def add(sig, start, gain=1.0, pan=0.0):
    i = idx(start); sig = sig[: max(0, N - i)]
    L[i:i + len(sig)] += sig * gain * (1 - max(0, pan))
    R[i:i + len(sig)] += sig * gain * (1 + min(0, pan))

def env(n, a, r, sustain=1.0):
    e = np.ones(n) * sustain
    na = max(1, int(a * SR)); nr = max(1, int(r * SR))
    e[:na] = np.linspace(0, sustain, na)
    if nr < n: e[-nr:] *= np.linspace(1, 0, nr)
    return e

def lowpass(x, cut):
    a = np.exp(-2 * np.pi * cut / SR); y = np.zeros_like(x); s = 0.0
    for i in range(len(x)):
        s = (1 - a) * x[i] + a * s; y[i] = s
    return y

hz = lambda m: 440 * 2 ** ((m - 69) / 12)

def pad(notes, dur, gain=0.05):
    n = idx(dur); t = np.arange(n) / SR; s = np.zeros(n)
    for m in notes:
        for det in (-0.12, 0.0, 0.12):
            f = hz(m + det)
            s += np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t)
    return s * env(n, 0.6, 0.9) * gain / len(notes)

def pluck(m, dur=0.5, gain=0.12):
    n = idx(dur); t = np.arange(n) / SR; f = hz(m)
    s = np.sin(2 * np.pi * f * t) + 0.45 * np.sin(4 * np.pi * f * t) * np.exp(-t * 18) + 0.2 * np.sin(6 * np.pi * f * t) * np.exp(-t * 30)
    return s * np.exp(-t * 7) * env(n, 0.004, 0.05) * gain

def kick(gain=0.5):
    n = idx(0.35); t = np.arange(n) / SR
    f = 110 * np.exp(-t * 28) + 45
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 11) * gain

def hat(gain=0.03):
    n = idx(0.06); x = rng.standard_normal(n)
    x = x - lowpass(x, 6000)
    return x * np.exp(-np.arange(n) / SR * 70) * gain

def whoosh(dur=0.55, gain=0.16, up=True):
    n = idx(dur); x = rng.standard_normal(n); out = np.zeros(n); s = 0.0
    cuts = np.linspace(300, 5000, n) if up else np.linspace(5000, 300, n)
    for i in range(n):
        a = np.exp(-2 * np.pi * cuts[i] / SR); s = (1 - a) * x[i] + a * s; out[i] = s
    e = np.sin(np.linspace(0, np.pi, n)) ** 2
    return out * e * gain * 3

def bell(m, gain=0.18, dur=1.6):
    n = idx(dur); t = np.arange(n) / SR; f = hz(m)
    s = np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 2.76 * t) * np.exp(-t * 4) + 0.25 * np.sin(2 * np.pi * f * 5.4 * t) * np.exp(-t * 8)
    return s * np.exp(-t * 2.6) * env(n, 0.003, 0.1) * gain

def riser(dur=0.5, gain=0.08, lo=62, hi=86):
    """A soft rising tone (no noise) leading into the drop."""
    n = idx(dur); t = np.arange(n) / SR
    f = hz(lo) * (hz(hi) / hz(lo)) ** (t / dur)
    s = np.sin(2 * np.pi * np.cumsum(f) / SR) + 0.3 * np.sin(4 * np.pi * np.cumsum(f) / SR)
    return s * np.sin(np.linspace(0, np.pi / 2, n)) ** 2 * env(n, 0.02, 0.06) * gain


def chime(m, gain=0.05):
    """The cut between two scenes: a short, soft mallet note in the key, instead of a swish."""
    n = idx(0.6); t = np.arange(n) / SR; f = hz(m)
    s = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 12)
    return s * np.exp(-t * 6) * env(n, 0.006, 0.08) * gain


def click(gain=0.25):
    n = idx(0.03); x = rng.standard_normal(n)
    return (x - lowpass(x, 2500)) * np.exp(-np.arange(n) / SR * 260) * gain

BF = 15                      # frames per beat
BEAT = BF / FPS              # 0.5 s
OVERFLOW = 6 * BF            # "Ça déborde."
SUCK = 8 * BF                # papers fly into the house
DROP = 9 * BF                # house reveal, the bed starts
DASH = 14 * BF               # dashboard scene
CLICK = DASH + 8 * BF        # "Marquer payé"
FEATURES = [DASH + 14 * BF + i * 8 * BF for i in range(N_FEATURES)]
WALL = FEATURES[-1] + 8 * BF
WALL_TITLE = WALL + 12 * BF
MOBILE = WALL + 16 * BF
OUTRO = MOBILE + 10 * BF
TOTAL = OUTRO + 12 * BF
N = int(TOTAL / FPS * SR) + SR
L = np.zeros(N); R = np.zeros(N)

# --- Hook: one hit per word, then the overflow and the suck into the house.
for k in range(6):
    add(kick(0.45), t_of(k * BF))
    add(pluck(50 + [0, 0, 3, 5, 7, 10][k], dur=0.4, gain=0.12), t_of(k * BF))
    add(hat(0.05), t_of(k * BF + BF / 2), pan=0.3)
add(pad([38, 44, 50], 1.8, gain=0.09), t_of(OVERFLOW))
add(kick(0.55), t_of(OVERFLOW)); add(kick(0.3), t_of(OVERFLOW + BF / 2))
add(kick(0.4), t_of(OVERFLOW + 2 * BF)); add(hat(0.05), t_of(OVERFLOW + BF))
for k in range(16):  # snare roll into the drop
    n = idx(0.08); x = rng.standard_normal(n) * np.exp(-np.arange(n) / SR * 40)
    add(x * 0.05 * (0.4 + k / 16), t_of(SUCK) + k * BEAT / 16)
add(riser(0.5, 0.07), t_of(SUCK))
add(kick(0.6), t_of(DROP)); add(bell(86, 0.18), t_of(DROP)); add(bell(81, 0.12), t_of(DROP + 4))

# --- Main bed from the drop to the outro: Dmaj9 - Bm7 - Gmaj7 - A6, one bar each.
CHORDS = [[50, 57, 62, 64, 66], [47, 54, 57, 62, 66], [43, 50, 54, 59, 62], [45, 52, 57, 61, 66]]
ARP = [[74, 69, 66, 69], [71, 66, 62, 66], [71, 67, 62, 67], [73, 69, 64, 69]]
bar = 4 * BEAT; k = 0; tt = t_of(DROP)
while tt < t_of(OUTRO) - 0.01:
    c = k % 4
    add(pad(CHORDS[c], bar + 0.6, gain=0.055), tt)
    add(pad([CHORDS[c][0] - 12], bar + 0.4, gain=0.05), tt)
    for b in range(4):
        beat_t = tt + b * BEAT
        full = beat_t >= t_of(DASH)
        for s8 in range(2):
            add(pluck(ARP[c][(b * 2 + s8) % 4], gain=0.065), beat_t + s8 * BEAT / 2, pan=-0.25 if s8 else 0.25)
        if full:
            add(kick(0.42), beat_t)
            add(hat(), beat_t + BEAT / 2, pan=0.2)
            add(hat(0.015), beat_t + BEAT / 4, pan=-0.2); add(hat(0.015), beat_t + 3 * BEAT / 4, pan=-0.2)
    tt += bar; k += 1

# --- Cuts, click and tiles.
# The cuts: a soft chime on the chord tones, no noise (the old swish sounded like pages turning).
for i, f in enumerate([DASH] + FEATURES + [MOBILE]):
    add(chime([78, 81, 85, 81][i % 4], gain=0.045), t_of(f), pan=0.2 if i % 2 else -0.2)
add(click(0.4), t_of(CLICK)); add(bell(88, 0.2), t_of(CLICK + 4)); add(bell(93, 0.12), t_of(CLICK + 8))
for i in range(20):  # two tiles per beat
    add(pluck(78 + [0, 2, 4, 7][i % 4], dur=0.22, gain=0.045), t_of(WALL + i * BF / 2), pan=0.3 if i % 2 else -0.3)
add(kick(0.55), t_of(WALL_TITLE)); add(bell(81, 0.14), t_of(WALL_TITLE))

# --- Outro: resolve on a wide D chord.
end = t_of(TOTAL)
add(pad([38, 50, 57, 62, 66, 69, 74], end - t_of(OUTRO) + 0.3, gain=0.09), t_of(OUTRO))
add(kick(0.55), t_of(OUTRO)); add(bell(74, 0.14), t_of(OUTRO + 44)); add(bell(81, 0.1), t_of(OUTRO + 48))

mix = np.stack([L, R], axis=1)[: idx(t_of(TOTAL))]
fade = idx(1.5); mix[-fade:] *= np.linspace(1, 0, fade)[:, None]
mix = np.tanh(mix * 1.6) / np.tanh(1.6) * 0.9
mix = mix / max(1e-9, np.abs(mix).max()) * 0.89
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((mix * 32767).astype("<i2").tobytes())
print("ok", mix.shape[0] / SR)
