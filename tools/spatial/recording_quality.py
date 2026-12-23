"""真人录制候选图像检查。只输出计数，不导出图片或逐键记录。"""
from collections import Counter, defaultdict
from hashlib import sha256

import cv2
import numpy as np

from tools.spatial.audit_recordings import audit, recordings


def decoded(path):
    try:
        data = path.read_bytes()
        if not data.startswith(b"\xff\xd8") or not data.rstrip().endswith(b"\xff\xd9"):
            return None
        return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None


def inspect(samples, events, images, read=decoded):
    by_file = defaultdict(list)

    def match(key, press, captured, name):
        by_file[name].append((key, press, captured))

    base = audit(samples, events, images, limits=(250,), on_match=match)
    stats = Counter(press=base["press"], matches=base["within_250"], files=len(by_file))
    keys = Counter()
    hashes = set()
    for name, uses in by_file.items():
        stats["shared_files"] += len(uses) > 1
        stats["extra_uses"] += len(uses)-1
        frame = read(images[name])
        if frame is None or not frame.size:
            stats["bad_file"] += 1
            continue
        stats["decoded"] += 1
        if np.ptp(frame.reshape(-1, frame.shape[-1]), axis=0).max() == 0:
            stats["solid"] += 1
            continue
        digest = sha256(str(frame.shape).encode() + frame.tobytes()).digest()
        stats["duplicate_pixels"] += digest in hashes
        hashes.add(digest)
        keys.update(key for key, _, _ in uses)
        stats["usable_presses"] += len(uses)
    return stats, keys, hashes


def main():
    total, seen, present = Counter(), set(), Counter()
    for _, samples, keys, images in recordings():
        counts, actions, hashes = inspect(samples, keys["events"], images)
        counts["cross_recording_overlap"] = len(seen & hashes)
        seen.update(hashes)
        present.update(actions.keys())
        total.update(counts)
        print("actions", len(actions), "top_count", max(actions.values(), default=0), dict(counts))
    print("total", dict(total), "action_support", dict(Counter(present.values())))


if __name__ == "__main__":
    main()
