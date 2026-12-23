"""从 Markdown 中的原创乐谱离线合成宣传片配乐。"""

import argparse
from dataclasses import dataclass
import filecmp
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import wave

import numpy as np


RATE = 44100
FFMPEG = Path(r"ffmpeg.exe")
TAU = 2 * np.pi
STRINGS = {"guzheng", "gliss", "pipa"}
PITCHED = {"epiano", "lead", "dizi", "pad", "bass", "arp", "pluck"} | STRINGS
DRUMS = {"kick", "snare", "clap", "hat", "openhat", "riser", "impact", "woodblock", "tom", "bell"}
PITCH_CLASS = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
PEAK_LIMIT = 10 ** (-1.1 / 20)


@dataclass(frozen=True)
class Event:
    beat: float
    duration: float
    hz: float
    velocity: float


@dataclass
class Track:
    name: str
    volume: float
    events: list[Event]


@dataclass
class Score:
    bpm: float
    beats: float
    sections: list
    tracks: list[Track]
    skipped: int


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("需要有限数值")
    return float(value)


def frequency(note):
    match = re.fullmatch(r"([A-Ga-g])([#b♯♭]?)(-?\d{1,2})", str(note).strip())
    if not match:
        raise ValueError("音名无效")
    letter, accidental, octave = match.groups()
    offset = {"#": 1, "♯": 1, "b": -1, "♭": -1, "": 0}[accidental]
    midi = 12 * (int(octave) + 1) + PITCH_CLASS[letter.upper()] + offset
    if not 0 <= midi <= 127:
        raise ValueError("音高超出 MIDI 音域")
    return 440 * 2 ** ((midi - 69) / 12)


def parse_score(markdown):
    body = markdown.lstrip("\ufeff").strip()
    blocks = re.findall(r"^`{3}[^\S\n]*(?:json)?[^\S\n]*\n(.*?)^`{3}[^\S\n]*$",
                        body, re.MULTILINE | re.DOTALL | re.IGNORECASE)
    for block in blocks or [body]:
        try:
            doc = json.loads(block)
        except (ValueError, RecursionError):
            continue
        if isinstance(doc, dict) and "tracks" in doc:
            break
    else:
        raise ValueError("没有找到含 tracks 的 JSON 乐谱")
    bpm = number(doc["bpm"])
    numerator, denominator = map(int, doc["time_signature"].split("/"))
    if min(bpm, numerator, denominator) <= 0:
        raise ValueError("拍号或速度无效")
    bar = numerator * 4 / denominator
    sections = []
    # Both score conventions timestamp notes from beat zero.
    first_bar = min(number(s["start_bar"]) for s in doc["sections"])
    origin = 1 if first_bar == 1 else 0
    for section in doc["sections"]:
        start = (number(section["start_bar"]) - origin) * bar
        if "end_bar" in section:
            end = (number(section["end_bar"]) - origin + 1) * bar
            if (section["start_beat"], section["end_beat"]) != (start, end):
                raise ValueError("小节和拍数不一致")
        else:
            end = start + number(section["bars"]) * bar
        if start < 0 or end <= start:
            raise ValueError("段落长度无效")
        sections.append((start, end, number(section.get("energy", .72))))
    beats = max(end for _, end, _ in sections)
    tracks = []
    skipped = 0
    for raw in doc["tracks"]:
        name = raw["name"]
        volume = number(raw["volume"])
        if not 0 <= volume <= 1:
            raise ValueError(f"{name} 音量超出范围")
        events = []
        for row in raw["events"]:
            try:
                if not isinstance(row, list) or len(row) != 4:
                    raise ValueError
                beat, duration, note, velocity = row
                beat, duration, velocity = map(number, (beat, duration, velocity))
                if not (0 <= beat < beats and duration > 0 and 0 <= velocity <= 1):
                    raise ValueError
                if name in PITCHED:
                    hz = frequency(note)
                elif name in DRUMS and note == "x":
                    hz = 0.0
                else:
                    raise ValueError
                events.append(Event(beat, min(duration, beats - beat), hz, velocity))
            except (TypeError, ValueError, OverflowError):
                skipped += 1
        tracks.append(Track(name, volume, events))
    return Score(bpm, beats, sections, tracks, skipped)


# Wavetables sum only harmonics below Nyquist. The harmonic roll-off applies
# the instrument's low-pass before lookup, including on detuned voices.
@lru_cache(maxsize=512)
def wavetable(shape, hz, cutoff, rate):
    size = 2048
    k = np.arange(1, min(size // 2, int(0.48 * rate / hz) + 1))
    saw = 1 / k
    square = (k % 2) / k
    triangle = square * np.cos((k - 1) * np.pi / 2) / k
    harmonics = {"lead": triangle, "pad": triangle, "bass": saw,
                 "arp": 0.82 * triangle + 0.18 * square,
                 "pluck": 0.72 * triangle + 0.28 * square}[shape]
    harmonics /= np.sqrt(1 + (k * hz / cutoff) ** 4)
    spectrum = np.zeros(size // 2 + 1, dtype=complex)
    spectrum[k] = -0.5j * size * harmonics
    table = np.fft.irfft(spectrum, n=size)
    return np.append(table, table[0]).astype(np.float32)


def oscillator(table, cycles):
    position = np.remainder(cycles, 1.0) * (len(table) - 1)
    i = position.astype(np.int32)
    return table[i] + (position - i) * (table[i + 1] - table[i])


# Attack, decay time constant, sustain, release, low-pass (Hz).
PATCH = {"epiano": (.007, 1.5, 0, .24, None),
         "lead": (.018, .60, .65, .16, 5200),
         "pad": (.42, .24, .85, .50, 1500),
         "bass": (.010, .100, .78, .08, 420),
         "pluck": (.003, .14, .025, .10, 3100),
         "arp": (.003, .068, .10, .14, 3300)}


def plucked(name, event, gate, rate, rng):
    """一圈弦长为一块缓冲，每圈双点平均损耗高次泛音，再插值补偿弦长。"""
    short = name == "pipa"
    tail = .27 if short else .55 if name == "gliss" else .86
    t = np.arange(round((gate + tail) * rate)) / rate
    period = max(4, round(rate / event.hz))
    phase = TAU * np.arange(period) / period
    ring = rng.standard_normal(period)
    ring = .42 * (ring - ring.mean()) + .53 * np.sin(phase) + .21 * np.sin(3*phase)
    weight = .18 if short else .32
    blocks = np.empty((int(np.ceil((len(t) + period) / period * 1.08)) + 2, period))
    for block in blocks:
        block[:] = ring
        ring = (1 - weight) * ring + weight * np.roll(ring, 1)
    bend = 1 - 2 ** (-30 / 1200)
    # Integrate a linear attack glide from -30 cents to concert pitch.
    u = np.minimum(t, .040)
    position = (t - bend * (u - u*u/.080)) * event.hz * (period + weight)
    tone = np.interp(position, np.arange(blocks.size), blocks.ravel())
    tone *= np.exp(-t / (.21 if short else .59 if name == "gliss" else 1.15))
    tone *= np.minimum(1, t/.002) * np.clip(1-(t-gate)/tail, 0, 1)**2
    if short and event.duration >= 1:
        strike = tone.copy()
        for offset in range(round(.081*rate), round(gate*rate), round(.081*rate)):
            tone[offset:] += .68 * strike[:len(tone)-offset]
    pan = rng.uniform(-.42,.1) if not short else rng.uniform(.25,.68)
    return .78 * tone[:,None] * np.sqrt([1-pan, 1+pan])


def flute(event, gate, rate, rng, slide_to):
    t = np.arange(round((gate+.105)*rate)) / rate
    hz = np.full_like(t, event.hz)
    if slide_to:
        hz *= (slide_to/event.hz) ** np.clip((t/gate-.30)/.70, 0, 1)
    hz *= 1 + .0047*np.sin(TAU*5.4*t)*np.clip((t-.2)/.12,0,1)
    phase = np.cumsum(hz) * TAU / rate
    breath = rng.standard_normal(len(t))
    breath = filtered(breath, 7900, rate) - filtered(breath, 2500, rate)
    breath *= .08 / max(.01, rms(breath))
    voice = np.sin(phase) + .25*np.sin(2*phase) + .19*np.sin(3*phase) + breath
    side = .38*np.cos(phase+.08*np.sin(3*t))
    env = np.minimum(t/min(.033, gate*.30), 1) * np.clip(1-(t-gate)/.105, 0, 1)**2
    return .51*env[:,None]*np.column_stack((voice+side,voice-side))


def tonal(name, event, gate, rate, rng, slide_to=None):
    if name in STRINGS:
        return plucked(name, event, gate, rate, rng)
    if name == "dizi":
        return flute(event, gate, rate, rng, slide_to)
    attack, decay, sustain, release, cutoff = PATCH[name]
    t = np.arange(math.ceil((gate + release) * rate)) / rate
    held = np.minimum(t, gate)
    env = np.minimum(held / attack, 1) * (
        sustain + (1 - sustain) * np.exp(-np.maximum(held - attack, 0) / decay))
    env *= np.clip(1 - np.maximum(t - gate, 0) / release, 0, 1) ** 2
    hz = event.hz
    cycles = hz * t
    if name == "epiano":
        phase = TAU * cycles
        index = (.4 + 1.8 * event.velocity ** 2) * np.exp(-t / .70)
        bell = 1.45 * event.velocity ** 2 * np.exp(-t / .55)
        # Roll off the high-ratio modulator near Nyquist.
        bell *= np.clip((.46 * rate / hz - 15) / 6, 0, 1)
        voice = np.sin(phase + index * np.sin(phase) + bell * np.sin(14 * phase))
        # A faint upper octave of the striking tine dies away before the body.
        upper = .34 * bell * np.clip((.46 * rate / hz - 29) / 6, 0, 1)
        voice += upper * np.sin(28 * phase + 1.7 * np.sin(phase))
        # Image the chord tones across the keyboard; the LFO runs across note-ons.
        key = round(12 * np.log2(hz / 440)) % 12
        lfo = np.sin(TAU * 3.1 * t + event.beat * 1.7)
        pan = .74 * np.sin(key * 2.4) + .13 * lfo
        # Two pickups hear the same hammer strike with different tine phases.
        pickup_phase = phase + np.pi / 2
        tine = .32 * np.sin(pickup_phase + index * np.sin(pickup_phase)
                            + bell * np.sin(14 * pickup_phase))
        pickups = np.column_stack((voice + tine, voice - tine))
        return (.46 * env * (1 + .035 * lfo))[:, None] * pickups * np.sqrt(
            np.column_stack((1 - pan, 1 + pan)))
    table = wavetable(name, hz, cutoff, rate)
    if name == "bass":
        sub = .89 * np.sin(TAU * cycles) + .11 * oscillator(table, cycles)
        return (.78 * np.tanh(1.35 * sub) * env)[:, None]
    if name in ("arp", "pluck"):
        pluck = oscillator(table, cycles) * env * .54
        pan = rng.uniform(-.8, .8)
        return pluck[:, None] * np.sqrt([1 - pan, 1 + pan])
    if name == "lead":
        vibrato = -np.expm1(-np.maximum(t - .15, 0) / .10)
        cycles += hz * .000085 * np.sin(TAU * 5.1 * t) * vibrato
        phase = TAU * cycles
        voice = .70 * np.sin(phase) + .30 * oscillator(table, cycles)
        voice += .09 * np.sin(2 * phase) * np.exp(-t / .24)
        # Air through the whistle, softly resonating above its pitched core.
        noise = rng.standard_normal(len(t))
        top = min(8200, 10 * hz)
        breath = filtered(noise, top, rate) - filtered(noise, min(.7 * top, 3.5 * hz), rate)
        voice += .138 * breath * (.60 + .40 * np.exp(-t / .14))
        # A quiet quadrature double opens up the whistle while the dry melody
        # remains intact when the channels are summed.
        side = .53 * np.cos(phase + .18 * np.sin(TAU * .8 * t))
        return (.60 * env)[:, None] * np.column_stack((voice + side, voice - side))
    voices = [(-7, -.99, .4), (-2, -.55, .13), (3, .55, .13), (8, .99, .4)]
    stereo = np.zeros((len(t), 2), np.float32)
    for cents, pan, weight in voices:
        voice = oscillator(table, cycles * 2 ** (cents / 1200) + rng.random())
        stereo += voice[:, None] * (weight * np.sqrt([1 - pan, 1 + pan]))
    return stereo * (env * .58)[:, None]


@lru_cache(maxsize=64)
def lowpass(cutoff, rate):
    n = np.arange(-31, 32)
    f = min(cutoff / rate, .47)
    kernel = 2 * f * np.sinc(2 * f * n) * np.hamming(len(n))
    return kernel / kernel.sum()


def filtered(noise, cutoff, rate):
    kernel = lowpass(cutoff, rate)
    return np.convolve(noise, kernel, mode="full")[len(kernel)//2:len(kernel)//2 + len(noise)]


def percussion(name, gate, rate, rng):
    modes = {"woodblock": ((785, .041, .72), (1760, .028, .44), (2550, .015, .16)),
             "tom": ((110, .17, .9), (172, .11, .41), (295, .06, .25)),
             "bell": ((1568, .52, .60), (2581, .39, .33), (4178, .27, .24), (5745, .16, .13))}
    if name in modes:
        t = np.arange(round(rate * modes[name][0][1] * 5)) / rate
        sound = sum(gain*np.exp(-t/tau)*np.sin(TAU*hz*t) for hz,tau,gain in modes[name])
        pan = {"woodblock": -.62, "tom": .18, "bell": .65}[name]
        return (.73*np.minimum(t/.0018,1)*sound)[:,None] * np.sqrt([1-pan,1+pan])
    lengths = {"kick": .32, "snare": .28, "clap": .20, "hat": .085,
               "openhat": .34, "riser": gate + .08,
               "impact": gate + .50}
    length = min(lengths[name], gate + (.50 if name == "impact" else .10))
    t = np.arange(max(2, round(length * rate))) / rate
    noise = rng.standard_normal(len(t))
    if name == "kick":
        phase = 55 * t + 84 * .028 * (-np.expm1(-t / .028))
        sound = (np.sin(TAU * phase) * np.exp(-t / .096)
                 + .08 * filtered(noise, 2800, rate) * np.exp(-t / .004))
    elif name == "snare":
        band = filtered(noise, 7900, rate) - filtered(noise, 1100, rate)
        skin = np.sin(TAU * (184 * t + .94 * (-np.expm1(-t / .021))))
        sound = .52 * band * np.exp(-t / .052) + .42 * skin * np.exp(-t / .049)
    elif name == "clap":
        band = filtered(noise, 2350, rate) - filtered(noise, 940, rate)
        envelope = np.zeros_like(t)
        for onset, decay in ((0, .005), (.011, .006), (.024, .034)):
            age = np.maximum(t - onset, 0)
            envelope += np.minimum(age / .0015, 1) * np.exp(-age / decay)
        sound = .95 * band * envelope
    elif name in ("hat", "openhat"):
        # Shelve the top octave down and leave a narrow, soft metallic sizzle.
        bright = .16 * noise + .84 * filtered(noise, 9800, rate) - filtered(noise, 4800, rate)
        decay = .020 if name == "hat" else .084
        sound = .35 * bright * np.exp(-t / decay)
    elif name == "riser":
        progress = np.minimum(t / gate, 1)
        sound = np.zeros_like(t)
        for i, center in enumerate(np.geomspace(320, 4400, 8)):
            band = filtered(noise, center * 1.35, rate) - filtered(noise, center * .63, rate)
            sound += np.maximum(1 - abs(progress * 7 - i), 0) * band
        sound *= .33 * progress ** 1.45
        sound *= np.clip(1 - (t - gate) / .08, 0, 1)
    else:
        boom = np.sin(TAU * (40 * t + 5 * (-np.expm1(-t / .12))))
        air = filtered(noise, 4700, rate) - filtered(noise, 420, rate)
        sound = .38 * boom * np.exp(-t / .23) + .14 * air * np.exp(-t / .24)
    declick = np.minimum(t / (.001 if name == "hat" else .002), 1)
    declick *= np.clip((t[-1] - t) / min(.024, length / 3), 0, 1)
    return (sound * declick)[:, None]


def echo(audio, seconds, taps, rate):
    dry = audio.copy()
    for i, gain in enumerate(taps, 1):
        offset = round(i * seconds * rate)
        if 0 < offset < len(audio):
            source = dry[:-offset, ::-1] if i % 2 else dry[:-offset]
            audio[offset:] += gain * source


def chorus(audio, rate):
    # Fractional stereo delay with independent modulation on each side.
    for ch, phase in enumerate((0, 2.1)):
        dry = audio[:, ch].copy()
        for start in range(0, len(dry), 65536):
            indices = np.arange(start, min(len(dry), start + 65536))
            delay = rate * (.016 + .0028 * np.sin(indices * (TAU * .43 / rate) + phase))
            pos = np.maximum(indices - delay, 0)
            lower = pos.astype(int)
            upper = np.minimum(lower + 1, len(dry) - 1)
            audio[indices, ch] += .25 * (dry[lower] + (pos - lower) * (dry[upper] - dry[lower]))


def room_impulse(rate, right):
    """Four feedback combs in parallel, then two serial all-pass diffusers."""
    ir = np.zeros(round(.96 * rate))
    for ms in (29.7, 37.1, 41.1, 43.7):
        delay = max(1, round(rate * (ms + 1.6 * right) / 1000))
        repeats = np.arange(1, (len(ir) - 1) // delay + 1)
        ir[repeats * delay] += .22 * 10 ** (-3 * (repeats - 1) * delay / (.74 * rate))
    for ms in (5.1, 1.7):
        delay = max(1, round(rate * (ms + .2 * right) / 1000))
        source = ir
        ir = -.55 * source
        for start in range(delay, len(ir), delay):
            part = slice(start, min(start + delay, len(ir)))
            prev = slice(start - delay, part.stop - delay)
            ir[part] += source[prev] + .55 * ir[prev]
    return filtered(ir, 4400, rate)


def add_room(mix, send, rate):
    for ch in range(2):
        impulse = room_impulse(rate, ch)
        block = 65536
        nfft = 1 << (block + len(impulse) - 2).bit_length()
        kernel = np.fft.rfft(impulse, n=nfft)
        for start in range(0, len(send), block):
            dry = send[start:start + block]
            feed = .80 * dry[:, ch] + .20 * dry[:, 1 - ch]
            wet = np.fft.irfft(np.fft.rfft(feed, n=nfft) * kernel, n=nfft)
            count = min(len(mix) - start, len(feed) + len(impulse) - 1)
            mix[start:start + count, ch] += wet[:count]


def duck_curve(score, rate, frames):
    curve = np.ones(frames, np.float32)
    beat_time = 60 / score.bpm
    t = np.arange(round(rate * min(.36, beat_time * .72))) / rate
    pump = (1 - np.exp(-t / .003)) * np.exp(-t / (.22 * beat_time))
    pump *= np.minimum((len(t) / rate - t) / .025, 1)
    for track in score.tracks:
        if track.name == "kick":
            for event in track.events:
                energy = next((e for a, b, e in score.sections if a <= event.beat < b), 0)
                start = round(event.beat * beat_time * rate)
                target = curve[start:start + len(t)]
                depth = .70 * np.clip((energy - .45) / .45, 0, 1)
                gain = 1 - depth * event.velocity * track.volume * pump[:len(target)]
                np.minimum(target, gain, out=target)
    return curve


def rms(audio):
    return np.sqrt(np.mean(np.square(audio), dtype=np.float64))


def db(value):
    return 20 * math.log10(value) if value > 0 else -math.inf


def master(audio, rate):
    level = rms(audio)
    if level == 0:
        return
    audio *= 10 ** (-16.15 / 20) / level
    np.tanh(audio, out=audio)
    # Adjacent boundaries use the lower gain, keeping the whole block under
    # ceiling. Interpolate through transients and recover over about 65 ms.
    block = max(1, round(rate * .004))
    indices = np.arange(0, len(audio), block)
    peaks = np.maximum.reduceat(np.max(np.abs(audio), axis=1), indices)
    gains = np.minimum(1, PEAK_LIMIT / np.maximum(peaks, 1e-9))
    bounds = np.r_[gains[0], np.minimum(gains[1:], gains[:-1]), gains[-1]]
    recovery = 1 - math.exp(-block / (rate * .065))
    for i in range(1, len(bounds)):
        bounds[i] = min(bounds[i], bounds[i-1] + recovery * (1 - bounds[i-1]))
    edges = np.r_[indices, len(audio)]
    for start in range(0, len(audio), 65536):
        pos = np.arange(start, min(start + 65536, len(audio)))
        audio[start:start + len(pos)] *= np.interp(pos, edges, bounds)[:, None]


def render(score, rate=RATE):
    beat_time = 60 / score.bpm
    frames = round(score.beats * beat_time * rate)
    mix = np.zeros((frames, 2), np.float32)
    send = np.zeros_like(mix)
    duck = duck_curve(score, rate, frames)
    sends = {"epiano": .14, "lead": .16, "pad": .25, "arp": .17, "pluck": .12,
             "clap": .17, "snare": .24, "hat": .035, "openhat": .05,
             "riser": .18, "impact": .20, "guzheng": .20, "gliss": .24,
             "dizi": .25, "pipa": .15, "bell": .26, "woodblock": .1, "tom": .16}
    levels = {}
    rng = np.random.default_rng(128)
    for track in score.tracks:
        stem = np.zeros_like(mix)
        name = track.name
        for i, event in enumerate(track.events):
            start = round(event.beat * beat_time * rate)
            gate = event.duration * beat_time
            if name in PITCHED:
                slide_to = None
                if name == "dizi" and event.duration <= .25 and i+1 < len(track.events):
                    nxt = track.events[i+1]
                    if nxt.duration >= 2*event.duration and abs(nxt.beat-event.beat-event.duration)<.04:
                        slide_to = nxt.hz
                voice = tonal(name, event, gate, rate, rng, slide_to)
            else:
                voice = percussion(name, gate, rate, rng)
            dest = stem[start:start + len(voice)]
            dest += voice[:len(dest)] * (track.volume * event.velocity)
        if name in ("lead", "dizi"):
            echo(stem, beat_time * .50, (.12, .04), rate)
        if name in ("arp", "pluck"):
            echo(stem, beat_time * .50, (.29, .13, .06), rate)
        if name in ("pad", "epiano"):
            chorus(stem, rate)
        if name == "bass":
            stem *= (.65 + .35 * duck[:, None])
        levels[name] = db(rms(stem))
        mix += stem
        if name in sends:
            send += sends[name] * stem
    add_room(mix, send, rate)
    if any(track.name == "guzheng" for track in score.tracks):
        side = .16 * (mix[:,0]-mix[:,1])
        mix[:,0] += side
        mix[:,1] -= side
    fade = min(frames, round(.24 * rate))
    mix[-fade:] *= np.cos(np.linspace(0, np.pi / 2, fade))[:, None] ** 2
    master(mix, rate)
    return mix, levels


def write_wav(path, audio, rate):
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        for start in range(0, len(audio), 65536):
            pcm = np.rint(audio[start:start + 65536] * 32767).astype("<i2")
            out.writeframesraw(pcm.tobytes())


def match_loudness(source, target, integrated=-14):
    base = [str(FFMPEG), "-nostdin", "-hide_banner", "-i", str(source)]
    spec = f"loudnorm=I={integrated}:TP=-1.6:LRA=11"
    scan = subprocess.run(base + ["-af", spec+":print_format=json", "-f", "null", "-"],
                          capture_output=True, creationflags=0x08000000, check=True)
    report = json.loads(scan.stderr[scan.stderr.rfind(b"{"):scan.stderr.rfind(b"}")+1])
    measured = ":".join("measured_"+k+"="+report["input_"+k.lower()] for k in ("I","TP","LRA","thresh"))
    subprocess.run(base + ["-v","error","-af",spec+":"+measured+":linear=true:offset="+report["target_offset"],
                           "-ar",str(RATE),"-c:a","pcm_s16le",str(target)],
                   creationflags=0x08000000, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("score", type=Path)
    parser.add_argument("wav", type=Path)
    args = parser.parse_args()
    if args.wav.suffix.lower() != ".wav":
        parser.error("输出文件需要 .wav 扩展名")
    if str(args.score) == "launch-v4":
        from tools.video.launch_music import compose
        from tools.video.promo_edit import publish
        with tempfile.TemporaryDirectory() as folder:
            dry, matched = Path(folder)/"dry.wav", Path(folder)/"matched.wav"
            write_wav(dry, compose(), RATE)
            match_loudness(dry, matched)
            publish(matched, args.wav)
        return
    start = time.perf_counter()
    walkthrough = str(args.score) == "walkthrough-v5"
    if walkthrough:
        from tools.video.walkthrough_music import compose
        score = compose()
    else:
        score = parse_score(args.score.read_text(encoding="utf-8-sig"))
    oriental = args.score.name == "79_music3_gemini.md" or any(t.name == "guzheng" for t in score.tracks)
    if oriental:
        required = STRINGS | {"dizi","epiano","pad","bass","kick","clap","hat","woodblock","tom","bell"}
        grid = [(0,16),(16,40),(40,72),(72,88),(88,104),(104,120)]
        if (score.skipped or score.bpm != 120 or [(a,b) for a,b,_ in score.sections] != grid
                or {t.name for t in score.tracks if t.events} != required or len(score.tracks)!=len(required)):
            raise ValueError("新版乐谱的事件、轨道或段落无效")
    print(f"有效事件 {sum(len(t.events) for t in score.tracks)}，跳过无效事件 {score.skipped}")
    audio, levels = render(score)
    args.wav.parent.mkdir(parents=True, exist_ok=True)
    mp3 = args.wav.with_name(args.wav.stem + (".mp3" if oriental else "_preview.mp3"))
    with tempfile.TemporaryDirectory() as tmp:
        dry = Path(tmp, "master.wav")
        preview = Path(tmp, "preview.mp3")
        write_wav(dry, audio, RATE)
        if oriental or walkthrough:
            matched = Path(tmp,"matched.wav")
            match_loudness(dry, matched, integrated=-16 if walkthrough else -14)
            dry = matched
        subprocess.run([str(FFMPEG), "-nostdin", "-v", "error", "-y", "-i", str(dry),
                        "-c:a", "libmp3lame", "-b:a", "192k", str(preview)],
                       creationflags=0x08000000, check=True)
        # Create files in the destination so Windows inherits its directory ACLs.
        for source, dest in ((dry, args.wav), (preview, mp3)):
            shutil.copyfile(source, dest)
            if not filecmp.cmp(source, dest, shallow=False):
                raise OSError(f"成品复制校验失败：{dest}")
    for name, level in levels.items():
        print(f"{name:8} RMS {level:6.2f} dBFS")
    print(f"WAV {len(audio)/RATE:.3f} s | RMS {db(rms(audio)):.2f} dBFS | "
          f"peak {db(np.max(np.abs(audio))):.2f} dBFS | {time.perf_counter()-start:.2f} s")
    print(f"MP3 {mp3} | 总耗时 {time.perf_counter()-start:.2f} s")


if __name__ == "__main__":
    main()
