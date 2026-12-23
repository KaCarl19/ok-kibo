"""60 秒产品演示原创谱。每段用实际剪点和拍数定义速度。"""

from tools.video.synth import Event, Score, Track, frequency


# (start second, end second, quarter notes per bar)
FORM = (
    (0, 2, (3.75,)),
    (2, 12, (4, 4, 4, 4, 3)),
    (12, 26, (4, 4, 4, 4, 4, 4, 3)),
    (26, 40, (4, 4, 4, 4, 4, 4, 3)),
    (40, 48, (4, 4, 4, 3)),
    (48, 53, (5, 4.5)),
    (53, 60, (4, 4, 5)),
)

# Close upper voicings leave the low register free for a short, round bass.
VOICINGS = {
    "D": ("D3", ("F#4", "A4", "C#5", "E5")),
    "G": ("G2", ("F#4", "A4", "B4", "D5")),
    "Bm": ("B2", ("D4", "F#4", "A4", "C#5")),
    "Em": ("E3", ("G4", "B4", "D5", "F#5")),
    "A": ("A2", ("E4", "F#4", "A4", "C#5")),
    "Dsus": ("D3", ("E4", "G4", "A4", "D5")),
    "D6": ("D3", ("F#4", "A4", "B4", "D5")),
}
HARMONY = (
    ("D6",),
    ("D", "G", "Bm", "A", "G"),
    ("D", "D", "Em", "G", "Bm", "A", "G"),
    ("Bm", "G", "D", "A", "Em", "G", "A"),
    ("D6", "G", "Bm", "A"),
    ("G", "A"),
    ("Bm", "Dsus", "D6"),
)


def compose():
    # Render on a nominal 114 BPM clock so echoes and ducking retain musical
    # times. Note starts and gates use each section's exact local tempo.
    clock = 114 / 60
    volumes = dict(epiano=.82, pad=.38, bass=.48, pluck=.81, arp=.50,
                   kick=.56, clap=.43, hat=.69)
    tracks = {name: Track(name, vol, []) for name, vol in volumes.items()}
    sections = []
    for part, (start, end, bars) in enumerate(FORM):
        seconds = (end - start) / sum(bars)
        sections.append((start * clock, end * clock, .76))
        elapsed = 0
        for bar, (length, chord) in enumerate(zip(bars, HARMONY[part], strict=True)):
            root, keys = VOICINGS[chord]

            def note(name, at, gate, pitch, velocity):
                beat = (start + seconds * (elapsed + at)) * clock
                if at < length:
                    hz = frequency(pitch) if pitch else 0.
                    duration = min(gate, length - at) * seconds * clock
                    tracks[name].events.append(Event(beat, duration, hz, velocity))

            def chord_at(at, gate, velocity):
                for i, pitch in enumerate(keys):
                    note("epiano", at + i * .018, gate, pitch, velocity - .016 * i)

            if part == 5 or part == 6 and bar == 2:
                chord_at(0, length - .55, .58)
                for pitch in (root, keys[0], keys[-1]):
                    note("pad", 0, length - .65, pitch, .54)
                if part == 5:
                    note("epiano", 2.75, .84, keys[1], .52)
                else:
                    note("epiano", 2.5, 2, "D4", .65)
                    note("pluck", 2.5, 1.1, "D5", .48)
            elif part == 0:
                note("pluck", 0, .7, "F#5", .77)
                chord_at(.03, 2.6, .49)
                note("pluck", 1.55, .4, "E5", .49)
                note("pluck", 2.5, .6, "A4", .59)
            else:
                # Off-beat chord answers and alternating two-bar pluck phrase.
                chord_at(.03 if bar % 2 == 0 else .51, .96, .55)
                chord_at(2.52, .53, .46)
                for at, gate, pitch, vel in (
                    (0, .84, root, .87), (1.53, .38, root, .56),
                    (2.25, .62, root, .74), (3.52, .32, keys[1][:-1] + "3", .53)
                ):
                    note("bass", at, gate, pitch, vel)
                for i in range(int(length)):
                    note("kick", i, .47, None, .78 if i % 2 == 0 else .63)
                    if i % 2:
                        note("clap", i + .016, .21, None, .61)
                    note("hat", i + .515, .16, None, .64 if i % 2 == 0 else .47)
                phrase = ((.75, 2), (1.5, 1), (3, 0)) if bar % 2 == 0 else ((.25, 1), (2, 3))
                for at, index in phrase:
                    note("pluck", at, .42, keys[index], .65)
                if part in (3, 4):
                    for at, index in ((.51, 0), (1.76, 1), (2.51, 2), (3.76, 1)):
                        pitch = keys[index]
                        if part == 4:
                            pitch = pitch[:-1] + str(int(pitch[-1]) + 1)
                        note("arp", at, .22, pitch, .48)
                if part in (2, 3, 6):
                    note("pad", .06, length - .62, keys[0], .42)
                    note("pad", .06, length - .62, keys[2], .39)
            elapsed += length
    return Score(114, 60 * clock, sections, list(tracks.values()), 0)
