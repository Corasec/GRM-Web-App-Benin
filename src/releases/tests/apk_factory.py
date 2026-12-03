"""Build minimal APKs with a binary AndroidManifest.xml (same format as aapt2) for the tests."""

import io
import struct
import zipfile

VERSION_CODE_ID, VERSION_NAME_ID = 0x0101021B, 0x0101021C


def _pad4(data):
    return data + b"\0" * (-len(data) % 4)


def _string_pool(strings, utf8):
    blob, offsets = b"", []
    for s in strings:
        offsets.append(len(blob))
        if utf8:
            raw = s.encode("utf-8")
            blob += bytes([len(s), len(raw)]) + raw + b"\0"
        else:
            blob += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    blob = _pad4(blob)
    header_size = 28
    strings_start = header_size + 4 * len(strings)
    size = strings_start + len(blob)
    header = struct.pack(
        "<HHIIIIII", 0x0001, header_size, size, len(strings), 0, 0x100 if utf8 else 0, strings_start, 0
    )
    return header + struct.pack(f"<{len(strings)}I", *offsets) + blob


def build_manifest(package="com.setcobj.grmapp", version_code=3, version_name="2.0.1", utf8=False, stripped=False):
    """``stripped``: attribute names emptied (only the resource map identifies them)."""
    names = ["", ""] if stripped else ["versionCode", "versionName"]
    strings = names + ["package", "manifest", version_name, package]
    pool = _string_pool(strings, utf8)
    res_map = struct.pack("<HHI", 0x0180, 8, 16) + struct.pack("<II", VERSION_CODE_ID, VERSION_NAME_ID)
    attrs = [
        (0, -1, 0x10, version_code),  # versionCode: int
        (1, 4, 0x03, 4),  # versionName: string
        (2, 5, 0x03, 5),  # package: string
    ]
    body = b"".join(struct.pack("<iiiHBBI", -1, name, raw, 8, 0, dtype, data) for name, raw, dtype, data in attrs)
    ext = struct.pack("<iiHHHHHH", -1, 3, 20, 20, len(attrs), 0, 0, 0)
    element = struct.pack("<HHIii", 0x0102, 16, 16 + len(ext) + len(body), 1, -1) + ext + body
    content = pool + res_map + element
    return struct.pack("<HHI", 0x0003, 8, 8 + len(content)) + content


def build_apk(**kwargs):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as apk:
        apk.writestr("AndroidManifest.xml", build_manifest(**kwargs))
        apk.writestr("classes.dex", b"dex")
    return buffer.getvalue()
