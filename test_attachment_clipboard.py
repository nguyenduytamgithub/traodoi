"""Clipboard conversion tests: native calls are replaced before any paste read."""
import ctypes
import importlib
import struct
import types
import unittest
from unittest.mock import patch
import zlib

try:
    clipboard = importlib.import_module("traodoi_clipboard")
except ModuleNotFoundError:
    clipboard = None


def dib(width, height, pixels, *, bits=24, compression=0, header_size=40,
        masks=(), colors=0):
    header = struct.pack("<IiiHHIIiiII", header_size, width, height, 1,
                         bits, compression, len(pixels), 0, 0, colors, 0)
    extra = struct.pack("<" + "I" * len(masks), *masks) if masks else b""
    if header_size > 40:
        header += extra + bytes(header_size - 40 - len(extra))
        extra = b""
    return header + extra + pixels


def png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data +
            struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))


def fixture_png(width=1, height=1, raw=b"\0\xff\0\0\xff"):
    return (b"\x89PNG\r\n\x1a\n" +
            png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))


def png_pixels(test, data):
    """Parse independently, verify every CRC and actual uncompressed scanline."""
    test.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
    offset, packed, header = 8, bytearray(), None
    while offset < len(data):
        size = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        body = data[offset + 8:offset + 8 + size]
        crc = struct.unpack_from(">I", data, offset + 8 + size)[0]
        test.assertEqual(crc, zlib.crc32(kind + body) & 0xffffffff)
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        if kind == b"IDAT":
            packed.extend(body)
        offset += size + 12
    test.assertEqual(offset, len(data))
    return header, zlib.decompress(packed)


class FakeFunction:
    def __init__(self, function):
        self.function = function
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.function(*args)


class NativeClipboard:
    """Read-only Win32 boundary; forbidden mutation methods are deliberately absent."""
    png_format = 49197

    def __init__(self, formats=None, *, can_open=True):
        self.formats = formats or {}
        self.events = []
        self.buffers = {key: ctypes.create_string_buffer(data)
                        for key, data in self.formats.items()}
        self.handles = {0x100000000 + key: key for key in self.formats}
        self.user32 = types.SimpleNamespace(
            OpenClipboard=FakeFunction(lambda owner: self.open(owner, can_open)),
            CloseClipboard=FakeFunction(self.close),
            IsClipboardFormatAvailable=FakeFunction(lambda key: key in self.formats),
            RegisterClipboardFormatW=FakeFunction(lambda name: self.png_format),
            GetClipboardData=FakeFunction(lambda key: 0x100000000 + key),
        )
        self.kernel32 = types.SimpleNamespace(
            GlobalSize=FakeFunction(lambda handle: len(self.formats[self.handles[handle]])),
            GlobalLock=FakeFunction(self.lock),
            GlobalUnlock=FakeFunction(self.unlock),
        )

    def open(self, owner, can_open):
        self.events.append(("open", owner))
        return can_open

    def close(self):
        self.events.append(("close",))
        return True

    def lock(self, handle):
        self.events.append(("lock", handle))
        return ctypes.addressof(self.buffers[self.handles[handle]])

    def unlock(self, handle):
        self.events.append(("unlock", handle))
        return True


class ClipboardTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(clipboard, "Task2 clipboard module has not been implemented")

    def assert_pixels(self, data, width, height, expected):
        header, raw = png_pixels(self, clipboard.dib_to_png(data))
        self.assertEqual(header, (width, height, 8, 6, 0, 0, 0))
        self.assertEqual(raw, expected)

    def payload(self, native, owner=None):
        with patch.object(clipboard, "_PLATFORM", "win32"), \
                patch.object(clipboard, "_windows_libraries",
                             return_value=(native.user32, native.kernel32)):
            return clipboard.clipboard_payload(owner)

    def mac(self, stdout, returncode=0):
        calls = []
        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr="boom")
        return clipboard._mac_clipboard_payload(run=run), calls

    def test_mac_file_urls_win_over_icon_image_and_are_absolute(self):
        payload, calls = self.mac('{"files": ["/Users/tam/Desktop/ghi chú.md", "/tmp/a.png"]}')
        self.assertEqual(("files", ["/Users/tam/Desktop/ghi chú.md", "/tmp/a.png"]), payload)
        argv, kwargs = calls[0]
        self.assertEqual(["/usr/bin/osascript", "-l", "JavaScript", "-e"], argv[:4])
        self.assertIs(kwargs["stdin"], clipboard.subprocess.DEVNULL)
        self.assertTrue(kwargs["timeout"])

    def test_mac_png_is_validated_and_text_only_is_not_intercepted(self):
        import base64
        image = fixture_png()
        payload, _ = self.mac('{"png": "%s"}' % base64.b64encode(image).decode())
        self.assertEqual(("image", image), payload)
        self.assertIsNone(self.mac("{}")[0])
        for bad in ('{"png": "not base64!"}', '{"png": "%s"}' % base64.b64encode(b"x" * 20).decode(),
                    '{"error": "size"}', '{"files": ["relative.txt"]}',
                    '{"files": []}', '{"files": %s}' % str(["/a%d" % i for i in range(11)]).replace("'", '"'),
                    "not json"):
            with self.subTest(bad=bad), self.assertRaises(clipboard.ClipboardError):
                self.mac(bad)
        with self.assertRaises(clipboard.ClipboardError):
            self.mac("{}", returncode=1)

    def test_24bit_bottom_up_padding_and_rgb(self):
        # Bottom row blue/white, top row red/green; each row has two padding bytes.
        data = dib(2, 2, b"\xff\0\0\xff\xff\xffXX\0\0\xff\0\xff\0YY")
        self.assert_pixels(data, 2, 2,
                           b"\0\xff\0\0\xff\0\xff\0\xff"
                           b"\0\0\0\xff\xff\xff\xff\xff\xff")

    def test_24bit_top_down_preserves_row_order(self):
        self.assert_pixels(dib(1, -2, b"\0\0\xffX\xff\0\0Y"), 1, 2,
                           b"\0\xff\0\0\xff\0\0\0\xff\xff")

    def test_rgb32_reserved_alpha_is_opaque(self):
        self.assert_pixels(dib(2, 1, b"\x03\x02\x01\0\x06\x05\x04\x80", bits=32),
                           2, 1, b"\0\x01\x02\x03\xff\x04\x05\x06\xff")

    def test_32bit_bitfields_after_info_header(self):
        self.assert_pixels(dib(1, 1, b"\x03\x02\x01\0", bits=32, compression=3,
                               masks=(0xff0000, 0xff00, 0xff)),
                           1, 1, b"\0\x01\x02\x03\xff")

    def test_v5_alpha_mask_preserves_transparency(self):
        self.assert_pixels(dib(1, -1, b"\x03\x02\x01\x80", bits=32,
                               compression=3, header_size=124,
                               masks=(0xff0000, 0xff00, 0xff, 0xff000000)),
                           1, 1, b"\0\x01\x02\x03\x80")

    def test_swapped_standard_bitfields_are_read_by_masks(self):
        self.assert_pixels(dib(1, 1, b"\x01\x02\x03\xff", bits=32, compression=3,
                               masks=(0xff, 0xff00, 0xff0000)),
                           1, 1, b"\0\x01\x02\x03\xff")

    def test_alpha_bitfields_header40(self):
        self.assert_pixels(dib(1, 1, b"\x03\x02\x01\x40", bits=32, compression=6,
                               masks=(0xff0000, 0xff00, 0xff, 0xff000000)),
                           1, 1, b"\0\x01\x02\x03\x40")

    def test_truncated_headers_masks_and_pixels_rejected(self):
        valid = dib(1, 1, b"\0\0\xff\0")
        bitfields = dib(1, 1, b"\0\0\0\0", bits=32, compression=3,
                        masks=(0xff0000, 0xff00, 0xff))
        for data in (b"", valid[:39], valid[:-1], bitfields[:48]):
            with self.subTest(length=len(data)), self.assertRaises(clipboard.ClipboardError):
                clipboard.dib_to_png(data)

    def test_oversized_and_invalid_dimensions_rejected_before_allocation(self):
        for width, height in ((0, 1), (-1, 1), (1, 0), (20000001, 1), (5000, 5000)):
            with self.subTest(width=width, height=height), self.assertRaises(clipboard.ClipboardError):
                clipboard.dib_to_png(dib(width, height, b""))

    def test_unsupported_compression_depth_and_masks_rejected(self):
        bad = [dib(1, 1, bytes(4), compression=1), dib(1, 1, bytes(4), bits=8),
               dib(1, 1, bytes(4), bits=32, compression=3,
                   masks=(0xff00, 0xff00, 0xff)),
               dib(1, 1, bytes(4), bits=32, compression=3, masks=(0xf800, 0x7e0, 0x1f))]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(clipboard.ClipboardError):
                clipboard.dib_to_png(data)

    def test_color_table_offset_is_respected(self):
        data = bytearray(dib(1, 1, b"\xaa\xbb\xcc\0\0\0\xff\0", colors=1))
        # biSizeImage counts pixel bytes only, excluding the color table.
        struct.pack_into("<I", data, 20, 4)
        self.assert_pixels(bytes(data),
                           1, 1, b"\0\xff\0\0\xff")

    def test_invalid_header_planes_and_v5_profile_rejected(self):
        valid = bytearray(dib(1, 1, bytes(4)))
        planes = bytearray(valid)
        struct.pack_into("<H", planes, 12, 2)
        profile = bytearray(dib(1, 1, bytes(4), header_size=124))
        struct.pack_into("<II", profile, 112, 124, 4)
        for data in (struct.pack("<I", 41) + valid[4:], planes, profile):
            with self.subTest(data=data), self.assertRaises(clipboard.ClipboardError):
                clipboard.dib_to_png(bytes(data))

    def test_plain_text_is_not_intercepted_and_clipboard_is_closed(self):
        native = NativeClipboard({13: "xin chào".encode("utf-16-le")})
        self.assertIsNone(self.payload(native))
        self.assertEqual(native.events, [("open", None), ("close",)])

    def test_native_png_has_priority_over_dib(self):
        png = fixture_png()
        native = NativeClipboard({NativeClipboard.png_format: png,
                                  8: dib(1, 1, b"\xff\0\0\0")})
        self.assertEqual(self.payload(native, 0x123456789), ("image", png))
        self.assertEqual(native.events[0], ("open", 0x123456789))
        self.assertEqual(native.events[-1], ("close",))
        self.assertEqual(native.events[1][1], 0x100000000 + NativeClipboard.png_format)
        self.assertEqual(native.events[2][0], "unlock")

    def test_dib_and_dibv5_adapters_return_actual_image(self):
        for fmt in (8, 17):
            native = NativeClipboard({fmt: dib(1, 1, b"\x03\x02\x01\0")})
            kind, png = self.payload(native)
            self.assertEqual(kind, "image")
            self.assertEqual(png_pixels(self, png)[1], b"\0\x01\x02\x03\xff")
            self.assertEqual(native.events[-1], ("close",))

    def test_unicode_hdrop_returns_all_absolute_paths(self):
        header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
        raw = header + "C:\\ảnh.png\0D:\\brief.txt\0\0".encode("utf-16-le")
        native = NativeClipboard({15: raw})
        self.assertEqual(self.payload(native), ("files", ["C:\\ảnh.png", "D:\\brief.txt"]))

    def test_invalid_hdrop_offsets_termination_and_paths_rejected(self):
        header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
        invalid = [b"", struct.pack("<IiiII", 19, 0, 0, 0, 1) + bytes(20),
                   header + "C:\\a\0".encode("utf-16-le"),
                   header + "relative.txt\0\0".encode("utf-16-le"),
                   header + b"x", header + b"\x00\xd8\0\0\0\0"]
        for raw in invalid:
            native = NativeClipboard({15: raw})
            with self.subTest(raw=raw), self.assertRaises(clipboard.ClipboardError):
                self.payload(native)
            self.assertEqual(native.events[-1], ("close",))

    def test_hdrop_over_ten_files_rejected(self):
        raw = (struct.pack("<IiiII", 20, 0, 0, 0, 1) +
               ("\0".join("C:\\%s.txt" % i for i in range(11)) + "\0\0").encode("utf-16-le"))
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(NativeClipboard({15: raw}))

    def test_clipboard_busy_never_closes_unopened_handle(self):
        native = NativeClipboard(can_open=False)
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(native)
        self.assertEqual(native.events, [("open", None)])

    def test_bad_image_unlocked_and_closed_on_conversion_error(self):
        native = NativeClipboard({8: b"malformed"})
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(native)
        self.assertEqual([event[0] for event in native.events], ["open", "lock", "unlock", "close"])

    def test_global_size_is_checked_before_memory_read(self):
        native = NativeClipboard({8: b"small"})
        native.kernel32.GlobalSize.function = lambda handle: 1000000000
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(native)
        self.assertEqual([event[0] for event in native.events], ["open", "close"])

    def test_null_global_lock_is_error_and_closes(self):
        native = NativeClipboard({8: bytes(40)})
        native.kernel32.GlobalLock.function = lambda handle: 0
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(native)
        self.assertEqual([event[0] for event in native.events], ["open", "close"])

    def test_64bit_win32_signatures_preserve_handles_and_size(self):
        native = NativeClipboard()
        self.payload(native)
        self.assertEqual(ctypes.sizeof(native.user32.GetClipboardData.restype), ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(native.kernel32.GlobalLock.restype, ctypes.c_void_p)
        self.assertEqual(native.kernel32.GlobalSize.restype, ctypes.c_size_t)
        self.assertEqual(native.user32.OpenClipboard.argtypes, [ctypes.c_void_p])
        self.assertEqual(native.kernel32.GlobalLock.argtypes, [ctypes.c_void_p])

    def test_invalid_png_crc_truncation_dimensions_and_data_rejected(self):
        valid = fixture_png()
        invalid = [valid[:-1], b"not PNG", valid[:25] + b"X" + valid[26:],
                   fixture_png(20000001, 1), fixture_png(raw=b"\0"),
                   fixture_png(raw=b"\x05\xff\0\0\xff"),
                   fixture_png(raw=bytes(50000))]
        for raw in invalid:
            native = NativeClipboard({NativeClipboard.png_format: raw})
            with self.subTest(raw=raw[:40]), self.assertRaises(clipboard.ClipboardError):
                self.payload(native)
            self.assertEqual(native.events[-1], ("close",))

    def test_large_valid_png_stream_is_checked_without_pixel_allocation(self):
        raw = (b"\0" + b"\x01\x02\x03\xff" * 300) * 100
        png = fixture_png(300, 100, raw)
        native = NativeClipboard({NativeClipboard.png_format: png})
        self.assertEqual(self.payload(native), ("image", png))

    def test_valid_adam7_png_and_global_allocation_padding(self):
        # A 1x1 Adam7 image has only pass 1; other passes are empty.
        png = (b"\x89PNG\r\n\x1a\n" +
               png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 1)) +
               png_chunk(b"IDAT", zlib.compress(b"\0\x01\x02\x03\xff")) +
               png_chunk(b"IEND", b""))
        native = NativeClipboard({NativeClipboard.png_format: png + bytes(16)})
        self.assertEqual(self.payload(native), ("image", png))

    def test_ansi_hdrop_and_empty_or_invalid_wide_flag_rejected(self):
        header = struct.pack("<IiiII", 20, 0, 0, 0, 0)
        self.assertEqual(self.payload(NativeClipboard({15: header + b"C:\\note.txt\0\0"})),
                         ("files", ["C:\\note.txt"]))
        for raw in (header + b"\0\0", struct.pack("<IiiII", 20, 0, 0, 0, 2) + bytes(10)):
            with self.subTest(raw=raw), self.assertRaises(clipboard.ClipboardError):
                self.payload(NativeClipboard({15: raw}))

    def test_null_data_handle_and_zero_size_close_clipboard(self):
        for method in ("GetClipboardData", "GlobalSize"):
            native = NativeClipboard({8: bytes(40)})
            library = native.user32 if method == "GetClipboardData" else native.kernel32
            getattr(library, method).function = lambda argument: 0
            with self.subTest(method=method), self.assertRaises(clipboard.ClipboardError):
                self.payload(native)
            self.assertEqual([event[0] for event in native.events], ["open", "close"])

    def test_bitmap_only_clipboard_reports_unsupported_image(self):
        native = NativeClipboard({2: bytes(20)})
        with self.assertRaises(clipboard.ClipboardError):
            self.payload(native)
        self.assertEqual(native.events[-1], ("close",))


if __name__ == "__main__":
    unittest.main()
