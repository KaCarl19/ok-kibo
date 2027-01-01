"""现场生成签名，只用临时目录和假地址。"""
from base64 import b64encode
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from src.kibo import modules as m, module_sign as sign
from tests import test_modules as base

INDEX = "https://example.invalid/list"
MIRROR = "https://example.invalid/package"


def row(raw, version="1.0.0", **change):
    one = dict(name="daily", version=version, API=1, min_app="1.2.0", needs={}, size=len(raw),
               sha256=base.digest(raw), urls=[MIRROR], date="2026-12-30", notes="试一试。")
    return dict(one, **change)


def setup(case):
    case.key = Ed25519PrivateKey.generate()
    case.swap(sign, "KEYS", {"k1": case.key.public_key().public_bytes_raw().hex(), "k2": ""})
    case.swap(m, "INDEX_URL", INDEX)
    case.serial = 0


def signed(case, *rows, **fields):
    case.serial += 1
    body = dict(schema=1, made="2026-12-30 16:20", serial=case.serial, revoked=[], modules=[
        dict({"API": 1, "min_app": "1.2.0", "date": "2026-12-29", "needs": {}}, **one) for one in rows])
    data = m.encode(dict(body, **fields))
    signature = case.key.sign(b"ok-kibo module list v1\n" + data)
    return m.encode(dict(format=1, key="k1", body=b64encode(data).decode(), sig=b64encode(signature).decode()))
