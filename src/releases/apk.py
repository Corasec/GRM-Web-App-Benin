"""
Read the identity of an APK (package, versionCode, versionName) from its binary AndroidManifest.xml,
so that a published release always carries the versionCode really built into the file. A wrong
versionCode would make phones offer the same update forever.

Minimal reader of Android's binary XML format (no external dependency): only the attributes of
the root <manifest> element are needed.
"""

import struct
import zipfile
from dataclasses import dataclass

RES_STRING_POOL_TYPE = 0x0001
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_RESOURCE_MAP_TYPE = 0x0180
UTF8_FLAG = 0x100
TYPE_STRING = 0x03
TYPE_INT_DEC = 0x10
TYPE_INT_HEX = 0x11

# Android framework resource ids, used when attribute names are stripped from the string pool
ATTR_IDS = {0x0101021B: "versionCode", 0x0101021C: "versionName"}


class ApkError(ValueError):
    pass


@dataclass
class ApkInfo:
    package: str
    version_code: int
    version_name: str


def _read_length(data, pos, utf8):
    if utf8:
        length = data[pos]
        if length & 0x80:
            return ((length & 0x7F) << 8) | data[pos + 1], pos + 2
        return length, pos + 1
    length = struct.unpack_from("<H", data, pos)[0]
    if length & 0x8000:
        return ((length & 0x7FFF) << 16) | struct.unpack_from("<H", data, pos + 2)[0], pos + 4
    return length, pos + 2


def _string_pool(data, start):
    count, _styles, flags, strings_start = struct.unpack_from("<IIII", data, start + 8)
    header_size = struct.unpack_from("<H", data, start + 2)[0]
    offsets = struct.unpack_from(f"<{count}I", data, start + header_size)
    utf8 = bool(flags & UTF8_FLAG)
    strings = []
    for offset in offsets:
        pos = start + strings_start + offset
        if utf8:
            _chars, pos = _read_length(data, pos, True)
            size, pos = _read_length(data, pos, True)
            strings.append(data[pos : pos + size].decode("utf-8", errors="replace"))
        else:
            chars, pos = _read_length(data, pos, False)
            strings.append(data[pos : pos + chars * 2].decode("utf-16-le", errors="replace"))
    return strings


def parse_manifest(data: bytes) -> ApkInfo:
    if len(data) < 8 or struct.unpack_from("<H", data, 0)[0] != 0x0003:
        raise ApkError("AndroidManifest.xml is not a compiled Android XML file")
    strings, resource_ids = [], []
    pos = struct.unpack_from("<H", data, 2)[0]
    while pos + 8 <= len(data):
        chunk_type, header_size, chunk_size = struct.unpack_from("<HHI", data, pos)
        if chunk_size <= 0:
            break
        if chunk_type == RES_STRING_POOL_TYPE:
            strings = _string_pool(data, pos)
        elif chunk_type == RES_XML_RESOURCE_MAP_TYPE:
            resource_ids = list(struct.unpack_from(f"<{(chunk_size - header_size) // 4}I", data, pos + header_size))
        elif chunk_type == RES_XML_START_ELEMENT_TYPE:
            ext = pos + header_size
            _ns, name, attr_start, attr_size, attr_count = struct.unpack_from("<iiHHH", data, ext)
            if strings[name] != "manifest":
                raise ApkError("The root element of the manifest is not <manifest>")
            values = {}
            for i in range(attr_count):
                a = ext + attr_start + i * attr_size
                _ans, aname, raw, _size, _res0, data_type, value = struct.unpack_from("<iiiHBBI", data, a)
                if 0 <= aname < len(resource_ids) and resource_ids[aname] in ATTR_IDS:
                    key = ATTR_IDS[resource_ids[aname]]
                else:
                    key = strings[aname] if 0 <= aname < len(strings) else ""
                if data_type == TYPE_STRING:
                    values[key] = strings[value]
                elif data_type in (TYPE_INT_DEC, TYPE_INT_HEX):
                    values[key] = value
                elif raw >= 0:
                    values[key] = strings[raw]
            try:
                return ApkInfo(
                    package=str(values["package"]),
                    version_code=int(values["versionCode"]),
                    version_name=str(values.get("versionName", "")),
                )
            except (KeyError, ValueError) as error:
                raise ApkError(f"The manifest has no {error}") from error
        pos += chunk_size
    raise ApkError("No <manifest> element found")


def read_apk_info(file) -> ApkInfo:
    """``file``: path or binary file object of an APK."""
    try:
        with zipfile.ZipFile(file) as apk:
            manifest = apk.read("AndroidManifest.xml")
    except (zipfile.BadZipFile, KeyError) as error:
        raise ApkError("Not an APK file") from error
    try:
        return parse_manifest(manifest)
    except (struct.error, IndexError) as error:
        raise ApkError("Unreadable AndroidManifest.xml") from error
