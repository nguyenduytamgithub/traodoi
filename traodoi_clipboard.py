"""Read Windows clipboard images/files without changing clipboard ownership or data.

PNG conversion uses only the standard library. Unsupported DIB compression,
indexed pixels and color profiles are rejected rather than guessed.
"""
import base64
import binascii
import ctypes
from ctypes import wintypes  # Importable on POSIX too; only Windows calls use it.
import json
from pathlib import PurePosixPath, PureWindowsPath
import struct
import subprocess
import sys
import zlib

_PLATFORM = sys.platform

MAX_PIXELS = 20_000_000
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_DIB_BYTES = MAX_PIXELS * 4 + 4096
MAX_DROP_BYTES = 1024 * 1024
CF_BITMAP = 2
CF_DIB = 8
CF_HDROP = 15
CF_DIBV5 = 17
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ClipboardError(ValueError):
    """A paste could not be read safely or uses an unsupported image format."""


def _dimensions(width, height):
    if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
        raise ClipboardError("Ảnh clipboard phải có kích thước hợp lệ, tối đa 20 triệu pixel.")


def _chunk(kind, data):
    checksum = zlib.crc32(data, zlib.crc32(kind)) & 0xffffffff
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def dib_to_png(data: bytes) -> bytes:
    """Convert a packed 24/32-bit Windows DIB into an RGBA PNG.

    BI_RGB's fourth byte is reserved, so it is made opaque. Explicit 8-bit
    alpha bitfields are retained. Rows may be bottom-up or top-down.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) < 40:
        raise ClipboardError("DIB clipboard bị thiếu header.")
    if len(data) > MAX_DIB_BYTES:
        raise ClipboardError("DIB clipboard vượt giới hạn kích thước.")
    (header_size, width, signed_height, planes, bits, compression,
     image_size, _x, _y, colors, _important) = struct.unpack_from("<IiiHHIIiiII", data)
    if header_size not in (40, 52, 56, 108, 124) or len(data) < header_size:
        raise ClipboardError("Header DIB không được hỗ trợ hoặc bị cắt ngắn.")
    height = abs(signed_height)
    _dimensions(width, height)
    if planes != 1 or bits not in (24, 32):
        raise ClipboardError("Chỉ hỗ trợ DIB 24-bit hoặc 32-bit, một mặt phẳng màu.")
    if compression not in (0, 3, 6) or (bits == 24 and compression != 0):
        raise ClipboardError("Kiểu nén DIB clipboard không được hỗ trợ.")
    if header_size == 124 and any(struct.unpack_from("<II", data, 112)):
        raise ClipboardError("DIB có color profile nhúng chưa được hỗ trợ.")

    offset = header_size
    shifts = (16, 8, 0)
    alpha_shift = None
    if compression in (3, 6):
        count = 4 if compression == 6 or header_size >= 56 else 3
        if header_size == 40:
            offset += count * 4
        elif header_size < 40 + count * 4:
            raise ClipboardError("DIB thiếu alpha bitfield.")
        if len(data) < 40 + count * 4:
            raise ClipboardError("DIB bị thiếu các bitfield màu.")
        masks = struct.unpack_from("<" + "I" * count, data, 40)
        standard = {0xff: 0, 0xff00: 8, 0xff0000: 16, 0xff000000: 24}
        if any(mask not in standard for mask in masks[:3]) or len(set(masks[:3])) != 3:
            raise ClipboardError("DIB cần các bitfield màu 8-bit riêng biệt.")
        shifts = tuple(standard[mask] for mask in masks[:3])
        if count == 4 and masks[3]:
            if masks[3] not in standard or masks[3] in masks[:3]:
                raise ClipboardError("Alpha bitfield DIB không hợp lệ.")
            alpha_shift = standard[masks[3]]
        elif compression == 6:
            raise ClipboardError("DIB alpha bitfield bị thiếu.")

    stride = ((width * bits + 31) // 32) * 4
    required = stride * height
    offset += colors * 4
    if (offset > len(data) or required > len(data) - offset or
            (image_size and (image_size < required or image_size > len(data) - offset))):
        raise ClipboardError("DIB clipboard bị thiếu dữ liệu pixel.")

    compressor = zlib.compressobj()
    compressed = bytearray()
    step = bits // 8
    for y in range(height):
        source_y = y if signed_height < 0 else height - 1 - y
        start = offset + source_y * stride
        row = bytearray(1 + width * 4)  # PNG filter 0, then RGBA pixels.
        for x in range(width):
            src = start + x * step
            dst = 1 + x * 4
            if compression == 0:
                row[dst:dst + 4] = bytes((data[src + 2], data[src + 1], data[src], 255))
            else:
                pixel = struct.unpack_from("<I", data, src)[0]
                row[dst:dst + 4] = bytes((*((pixel >> shift) & 255 for shift in shifts),
                                         255 if alpha_shift is None else (pixel >> alpha_shift) & 255))
        compressed.extend(compressor.compress(row))
        if len(compressed) > MAX_IMAGE_BYTES:
            raise ClipboardError("Ảnh PNG clipboard vượt giới hạn 25 MiB.")
    compressed.extend(compressor.flush())
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = PNG_SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")
    if len(png) > MAX_IMAGE_BYTES:
        raise ClipboardError("Ảnh PNG clipboard vượt giới hạn 25 MiB.")
    return png


def _png_layout(width, height, depth, color, interlace):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    passes = ((0, 0, 1, 1),) if not interlace else (
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
    layout = []
    for x, y, dx, dy in passes:
        columns = max(0, (width - x + dx - 1) // dx)
        rows = max(0, (height - y + dy - 1) // dy)
        if columns and rows:
            layout.append(((columns * channels * depth + 7) // 8 + 1, rows))
    return layout


def _validate_png(data):
    """Validate bounded PNG structure and scanlines without allocating decoded pixels."""
    if len(data) > MAX_IMAGE_BYTES or not data.startswith(PNG_SIGNATURE):
        raise ClipboardError("PNG clipboard không hợp lệ hoặc vượt giới hạn 25 MiB.")
    position, layout, idats = 8, None, []
    palette = False
    idat_finished = False
    color = None
    end = None
    while position < len(data):
        if len(data) - position < 12:
            raise ClipboardError("PNG clipboard bị cắt ngắn.")
        size = struct.unpack_from(">I", data, position)[0]
        kind = data[position + 4:position + 8]
        if size > len(data) - position - 12:
            raise ClipboardError("PNG clipboard có chunk bị cắt ngắn.")
        body = memoryview(data)[position + 8:position + 8 + size]
        checksum = struct.unpack_from(">I", data, position + 8 + size)[0]
        if checksum != zlib.crc32(body, zlib.crc32(kind)) & 0xffffffff:
            raise ClipboardError("PNG clipboard sai checksum.")
        if layout is None and kind != b"IHDR":
            raise ClipboardError("PNG clipboard thiếu IHDR đầu tiên.")
        if kind == b"IHDR":
            if layout is not None or size != 13:
                raise ClipboardError("PNG clipboard có IHDR không hợp lệ.")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", body)
            _dimensions(width, height)
            depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
                      4: (8, 16), 6: (8, 16)}
            if (color not in depths or depth not in depths[color] or compression != 0 or
                    filtering != 0 or interlace not in (0, 1)):
                raise ClipboardError("PNG clipboard có định dạng pixel không hợp lệ.")
            layout = _png_layout(width, height, depth, color, interlace)
        elif kind == b"PLTE":
            if palette or idats or not size or size % 3 or size > 768 or color in (0, 4):
                raise ClipboardError("PNG clipboard có bảng màu không hợp lệ.")
            palette = True
        elif kind == b"IDAT":
            if idat_finished or (color == 3 and not palette):
                raise ClipboardError("PNG clipboard có dữ liệu ảnh không hợp lệ.")
            idats.append(body)
        elif kind == b"IEND":
            if size or not idats:
                raise ClipboardError("PNG clipboard thiếu dữ liệu ảnh.")
            end = position + 12
            # GlobalSize can include zero-filled HGLOBAL allocation padding.
            if any(memoryview(data)[end:]):
                raise ClipboardError("PNG clipboard có dữ liệu thừa sau IEND.")
            break
        elif kind[0] & 32 == 0:
            raise ClipboardError("PNG clipboard có critical chunk không hỗ trợ.")
        if idats and kind != b"IDAT":
            idat_finished = True
        position += size + 12
    if end is None:
        raise ClipboardError("PNG clipboard thiếu IEND.")

    expected = sum(stride * rows for stride, rows in layout)
    total, pass_index = 0, 0
    stride, rows_left = layout[0]
    row_left = stride
    inflater = zlib.decompressobj()
    try:
        for packed in idats:
            pending = packed
            while pending:
                decoded = inflater.decompress(pending, min(65536, expected - total + 1))
                pending = inflater.unconsumed_tail
                if inflater.unused_data:
                    raise ClipboardError("PNG clipboard có dữ liệu nén thừa.")
                total += len(decoded)
                if total > expected:
                    raise ClipboardError("PNG clipboard giải nén vượt kích thước khai báo.")
                cursor = 0
                while cursor < len(decoded):
                    if row_left == stride and decoded[cursor] > 4:
                        raise ClipboardError("PNG clipboard có bộ lọc scanline không hợp lệ.")
                    take = min(row_left, len(decoded) - cursor)
                    cursor += take
                    row_left -= take
                    if row_left == 0:
                        rows_left -= 1
                        if rows_left == 0 and pass_index + 1 < len(layout):
                            pass_index += 1
                            stride, rows_left = layout[pass_index]
                        row_left = stride
        if total != expected or not inflater.eof:
            raise ClipboardError("PNG clipboard có dữ liệu pixel bị cắt ngắn.")
    except zlib.error as exc:
        raise ClipboardError("PNG clipboard có dữ liệu nén không hợp lệ.") from exc
    return data[:end]


def _drop_files(data):
    if len(data) < 20:
        raise ClipboardError("Danh sách file clipboard bị thiếu header.")
    offset, _x, _y, _nonclient, wide = struct.unpack_from("<IiiII", data)
    if offset < 20 or offset >= len(data) or wide not in (0, 1):
        raise ClipboardError("Danh sách file clipboard có offset không hợp lệ.")
    raw = data[offset:]
    try:
        if wide:
            if len(raw) % 2 or offset % 2:
                raise ClipboardError("Danh sách file Unicode clipboard bị cắt ngắn.")
            text = raw.decode("utf-16-le")
        else:
            text = raw.decode("mbcs" if sys.platform == "win32" else "cp1252")
    except UnicodeDecodeError as exc:
        raise ClipboardError("Tên file clipboard không có mã hóa hợp lệ.") from exc
    terminator = text.find("\0\0")
    if terminator < 0 or any(character != "\0" for character in text[terminator + 2:]):
        raise ClipboardError("Danh sách file clipboard thiếu dấu kết thúc.")
    paths = text[:terminator].split("\0")
    if (not paths or len(paths) > 10 or
            any(not path or not PureWindowsPath(path).is_absolute() for path in paths)):
        raise ClipboardError("Clipboard cần từ 1 đến 10 file có đường dẫn tuyệt đối.")
    return paths


def _windows_libraries():
    if sys.platform != "win32":
        raise ClipboardError("Đọc ảnh clipboard chỉ được hỗ trợ trên Windows.")
    return (ctypes.WinDLL("user32", use_last_error=True),
            ctypes.WinDLL("kernel32", use_last_error=True))


def _signatures(user32, kernel32):
    signatures = (
        (user32.OpenClipboard, [ctypes.c_void_p], wintypes.BOOL),
        (user32.CloseClipboard, [], wintypes.BOOL),
        (user32.IsClipboardFormatAvailable, [wintypes.UINT], wintypes.BOOL),
        (user32.RegisterClipboardFormatW, [wintypes.LPCWSTR], wintypes.UINT),
        (user32.GetClipboardData, [wintypes.UINT], ctypes.c_void_p),
        (kernel32.GlobalSize, [ctypes.c_void_p], ctypes.c_size_t),
        (kernel32.GlobalLock, [ctypes.c_void_p], ctypes.c_void_p),
        (kernel32.GlobalUnlock, [ctypes.c_void_p], wintypes.BOOL),
    )
    for function, arguments, result in signatures:
        function.argtypes = arguments
        function.restype = result


def _global_bytes(user32, kernel32, format_id, limit):
    handle = user32.GetClipboardData(format_id)
    if not handle:
        raise ClipboardError("Không lấy được dữ liệu clipboard.")
    size = kernel32.GlobalSize(handle)
    if not size or size > limit:
        raise ClipboardError("Dữ liệu clipboard trống hoặc vượt giới hạn kích thước.")
    pointer = kernel32.GlobalLock(handle)
    if not pointer:
        raise ClipboardError("Không khóa được dữ liệu clipboard để đọc.")
    try:
        return ctypes.string_at(pointer, size)
    finally:
        kernel32.GlobalUnlock(handle)


# Read-only AppKit pasteboard query (JXA). File URLs come first: a file copied in
# Finder also carries its icon as an image, which must not be pasted instead.
_MAC_PASTEBOARD = """(function () {
  ObjC.import("AppKit");
  var board = $.NSPasteboard.generalPasteboard;
  var options = $.NSMutableDictionary.alloc.init;
  options.setObjectForKey($.NSNumber.numberWithBool(true), $.NSPasteboardURLReadingFileURLsOnlyKey);
  var urls = board.readObjectsForClassesOptions($.NSArray.arrayWithObject($.NSURL), options);
  if (urls && !urls.isNil() && Number(urls.count) > 0) {
    var paths = [];
    for (var i = 0; i < Number(urls.count) && i < 11; i++) paths.push(urls.objectAtIndex(i).path.js);
    return JSON.stringify({files: paths});
  }
  var data = board.dataForType($.NSPasteboardTypePNG);
  if (!data || data.isNil() || Number(data.length) === 0) {
    var tiff = board.dataForType($.NSPasteboardTypeTIFF);
    if (tiff && !tiff.isNil() && Number(tiff.length) > 0) {
      var rep = $.NSBitmapImageRep.imageRepWithData(tiff);
      if (rep && !rep.isNil()) {
        data = rep.representationUsingTypeProperties($.NSBitmapImageFileTypePNG, $.NSDictionary.dictionary);
      }
    }
  }
  if (data && !data.isNil() && Number(data.length) > 0) {
    if (Number(data.length) > %d) return JSON.stringify({error: "size"});
    return JSON.stringify({png: data.base64EncodedStringWithOptions(0).js});
  }
  return JSON.stringify({});
})()""" % MAX_IMAGE_BYTES


def _mac_clipboard_payload(run=subprocess.run):
    try:
        result = run(["/usr/bin/osascript", "-l", "JavaScript", "-e", _MAC_PASTEBOARD],
                     stdin=subprocess.DEVNULL, capture_output=True, text=True,
                     encoding="utf-8", timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ClipboardError("Không đọc được clipboard macOS; hãy thử dán lại.") from exc
    if result.returncode != 0:
        raise ClipboardError("Không đọc được clipboard macOS; hãy thử dán lại.")
    try:
        payload = json.loads(result.stdout.strip() or "{}")
    except ValueError as exc:
        raise ClipboardError("Clipboard macOS trả dữ liệu không hợp lệ.") from exc
    if not isinstance(payload, dict):
        raise ClipboardError("Clipboard macOS trả dữ liệu không hợp lệ.")
    if "error" in payload:
        raise ClipboardError("Ảnh clipboard vượt giới hạn 25 MiB.")
    if "files" in payload:
        paths = payload["files"]
        if (not isinstance(paths, list) or not 1 <= len(paths) <= 10 or
                any(not isinstance(path, str) or not PurePosixPath(path).is_absolute()
                    for path in paths)):
            raise ClipboardError("Clipboard cần từ 1 đến 10 file có đường dẫn tuyệt đối.")
        return "files", paths
    if "png" in payload:
        try:
            data = base64.b64decode(payload["png"], validate=True)
        except (TypeError, ValueError, binascii.Error) as exc:
            raise ClipboardError("Ảnh clipboard macOS không hợp lệ.") from exc
        return "image", _validate_png(data)
    return None


def clipboard_payload(owner_hwnd=None):
    """Return ('image', PNG), ('files', paths), or None for ordinary text paste.

    Reads only: no EmptyClipboard, SetClipboardData, or ownership transfer.
    Callers should display ClipboardError and retain their unsent draft.
    """
    if _PLATFORM == "darwin":
        return _mac_clipboard_payload()
    user32, kernel32 = _windows_libraries()
    _signatures(user32, kernel32)
    if not user32.OpenClipboard(owner_hwnd):
        raise ClipboardError("Clipboard đang bận; hãy thử dán lại.")
    try:
        png_format = user32.RegisterClipboardFormatW("PNG")
        if png_format and user32.IsClipboardFormatAvailable(png_format):
            raw = _global_bytes(user32, kernel32, png_format, MAX_IMAGE_BYTES)
            return "image", _validate_png(raw)
        for format_id in (CF_DIBV5, CF_DIB):
            if user32.IsClipboardFormatAvailable(format_id):
                raw = _global_bytes(user32, kernel32, format_id, MAX_DIB_BYTES)
                return "image", dib_to_png(raw)
        if user32.IsClipboardFormatAvailable(CF_HDROP):
            raw = _global_bytes(user32, kernel32, CF_HDROP, MAX_DROP_BYTES)
            return "files", _drop_files(raw)
        if user32.IsClipboardFormatAvailable(CF_BITMAP):
            raise ClipboardError("Ảnh clipboard cần định dạng PNG hoặc DIB; hãy sao chép lại ảnh.")
        return None
    finally:
        user32.CloseClipboard()
