"""Pure-Python QR Code generator for the Telegram bot.

Byte mode, error correction level M, versions 1-20 (up to 663 bytes,
enough for every Xray share link). The PNG image is built on the server
with the standard library only, so no third-party package and no online
QR service is involved.
"""
import struct
import zlib

# Bumped when the encoder/PNG output changes. `menu bot` diagnostics and the
# tests print this so a live server's installed copy can be compared.
QR_ENCODER_VERSION = "2"
PHOTO_SCALE = 11
PHOTO_BORDER = 6

_MAX_VERSION = 20

# (ec_codewords_per_block, ((block_count, data_codewords), ...)) for EC level M.
_ECC_M = {
    1: (10, ((1, 16),)),
    2: (16, ((1, 28),)),
    3: (26, ((1, 44),)),
    4: (18, ((2, 32),)),
    5: (24, ((2, 43),)),
    6: (16, ((4, 27),)),
    7: (18, ((4, 31),)),
    8: (22, ((2, 38), (2, 39))),
    9: (22, ((3, 36), (2, 37))),
    10: (26, ((4, 43), (1, 44))),
    11: (30, ((1, 50), (4, 51))),
    12: (22, ((6, 36), (2, 37))),
    13: (22, ((8, 37), (1, 38))),
    14: (24, ((4, 40), (5, 41))),
    15: (24, ((5, 41), (5, 42))),
    16: (28, ((7, 45), (3, 46))),
    17: (28, ((10, 46), (1, 47))),
    18: (26, ((9, 43), (4, 44))),
    19: (26, ((3, 44), (11, 45))),
    20: (26, ((3, 41), (13, 42))),
}

# Alignment pattern centre coordinates per version.
_ALIGN = {
    1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34),
    7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46), 10: (6, 28, 50),
    11: (6, 30, 54), 12: (6, 32, 58), 13: (6, 34, 62), 14: (6, 26, 46, 66),
    15: (6, 26, 48, 70), 16: (6, 26, 50, 74), 17: (6, 30, 54, 78),
    18: (6, 30, 56, 82), 19: (6, 30, 58, 86), 20: (6, 34, 62, 90),
}

# GF(256) tables, primitive polynomial 0x11D.
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    gen = [1]
    for i in range(n):
        root = _EXP[i]
        nxt = [0] * (len(gen) + 1)
        for j, coef in enumerate(gen):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        gen = nxt
    return gen


def _rs_ecc(data, n):
    gen = _rs_generator(n)
    res = list(data) + [0] * n
    for i in range(len(data)):
        coef = res[i]
        if coef:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data):]


def _data_codewords(version):
    _ec, groups = _ECC_M[version]
    return sum(count * size for count, size in groups)


def _pick_version(payload_len):
    for version in range(1, _MAX_VERSION + 1):
        header_bits = 4 + (8 if version <= 9 else 16)
        if header_bits + 8 * payload_len <= _data_codewords(version) * 8:
            return version
    raise ValueError("data is too long for a QR code")


def _make_codewords(payload, version):
    bits = []

    def push(value, length):
        for i in range(length - 1, -1, -1):
            bits.append((value >> i) & 1)

    push(0b0100, 4)  # byte mode
    push(len(payload), 8 if version <= 9 else 16)
    for byte in payload:
        push(byte, 8)
    capacity_bits = _data_codewords(version) * 8
    push(0, min(4, capacity_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        value = 0
        for bit in bits[i:i + 8]:
            value = (value << 1) | bit
        codewords.append(value)
    pads = (0xEC, 0x11)
    pad_i = 0
    while len(codewords) < _data_codewords(version):
        codewords.append(pads[pad_i % 2])
        pad_i += 1

    ec_len, groups = _ECC_M[version]
    blocks = []
    pos = 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(codewords[pos:pos + size])
            pos += size
    ecc_blocks = [_rs_ecc(block, ec_len) for block in blocks]
    out = []
    max_data = max(len(b) for b in blocks)
    for i in range(max_data):
        for block in blocks:
            if i < len(block):
                out.append(block[i])
    for i in range(ec_len):
        for ecc in ecc_blocks:
            out.append(ecc[i])
    return out


def _mask_bit(mask, x, y):
    if mask == 0:
        return (x + y) % 2 == 0
    if mask == 1:
        return y % 2 == 0
    if mask == 2:
        return x % 3 == 0
    if mask == 3:
        return (x + y) % 3 == 0
    if mask == 4:
        return (x // 3 + y // 2) % 2 == 0
    if mask == 5:
        return (x * y) % 2 + (x * y) % 3 == 0
    if mask == 6:
        return ((x * y) % 2 + (x * y) % 3) % 2 == 0
    return ((x + y) % 2 + (x * y) % 3) % 2 == 0


class _Canvas:
    def __init__(self, version):
        self.version = version
        self.size = version * 4 + 17
        self.dark = [[0] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]

    def set_func(self, x, y, dark):
        if 0 <= x < self.size and 0 <= y < self.size:
            self.dark[y][x] = 1 if dark else 0
            self.fixed[y][x] = True

    def draw_finder(self, cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                dist = max(abs(dx), abs(dy))
                self.set_func(cx + dx, cy + dy, dist not in (2, 4))

    def draw_alignment(self, cx, cy):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                self.set_func(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def draw_format(self, mask):
        data = mask  # EC level M = 00
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412

        def bit(i):
            return (bits >> i) & 1

        n = self.size
        for i in range(6):
            self.set_func(8, i, bit(i))
        self.set_func(8, 7, bit(6))
        self.set_func(8, 8, bit(7))
        self.set_func(7, 8, bit(8))
        for i in range(9, 15):
            self.set_func(14 - i, 8, bit(i))
        for i in range(8):
            self.set_func(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_func(8, n - 15 + i, bit(i))

    def draw_version(self):
        if self.version < 7:
            return
        rem = self.version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = (self.version << 12) | rem
        n = self.size
        for i in range(18):
            dark = (bits >> i) & 1
            a = n - 11 + i % 3
            b = i // 3
            self.set_func(a, b, dark)
            self.set_func(b, a, dark)

    def draw_functions(self):
        n = self.size
        for i in range(n):
            self.set_func(6, i, i % 2 == 0)
            self.set_func(i, 6, i % 2 == 0)
        self.draw_finder(3, 3)
        self.draw_finder(n - 4, 3)
        self.draw_finder(3, n - 4)
        pos = _ALIGN[self.version]
        for i, cy in enumerate(pos):
            for j, cx in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or \
                        (i == len(pos) - 1 and j == 0):
                    continue
                self.draw_alignment(cx, cy)
        self.draw_format(0)  # reserve the format modules for data placement
        self.set_func(8, n - 8, True)  # always-dark module
        self.draw_version()

    def place_data(self, codewords, mask):
        n = self.size
        total_bits = len(codewords) * 8
        bit_index = 0
        x_right = n - 1
        while x_right >= 1:
            if x_right == 6:
                x_right = 5
            for vert in range(n):
                for j in range(2):
                    x = x_right - j
                    upward = ((x_right + 1) & 2) == 0
                    y = (n - 1 - vert) if upward else vert
                    if self.fixed[y][x]:
                        continue
                    value = 0
                    if bit_index < total_bits:
                        value = (codewords[bit_index >> 3] >> (7 - (bit_index & 7))) & 1
                    bit_index += 1
                    if _mask_bit(mask, x, y):
                        value ^= 1
                    self.dark[y][x] = value
            x_right -= 2

    def penalty(self):
        n = self.size
        m = self.dark
        score = 0
        for row in m:
            score += _run_penalty(row)
        for x in range(n):
            score += _run_penalty([m[y][x] for y in range(n)])
        for y in range(n - 1):
            for x in range(n - 1):
                c = m[y][x]
                if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        for y in range(n):
            score += _finder_like_penalty(m[y])
        for x in range(n):
            score += _finder_like_penalty([m[y][x] for y in range(n)])
        dark = sum(sum(row) for row in m)
        total = n * n
        k = abs(dark * 100 - total * 50) // (total * 5)
        score += k * 10
        return score


def _run_penalty(line):
    score = 0
    run = 1
    prev = line[0]
    for value in line[1:]:
        if value == prev:
            run += 1
        else:
            if run >= 5:
                score += run - 2
            prev = value
            run = 1
    if run >= 5:
        score += run - 2
    return score


def _finder_like_penalty(line):
    score = 0
    n = len(line)
    data = "".join("1" if v else "0" for v in line)
    for i in range(n - 6):
        if data[i:i + 7] != "1011101":
            continue
        before = data[max(0, i - 4):i]
        after = data[i + 7:i + 11]
        if before == "0000" or after == "0000":
            score += 40
    return score


def make_qr_matrix(text, mask=None):
    """Return the QR module matrix (list of rows, 1 = dark) for text."""
    payload = str(text).encode("utf-8")
    version = _pick_version(len(payload))
    codewords = _make_codewords(payload, version)
    canvas = _Canvas(version)
    canvas.draw_functions()
    if mask is None:
        best = None
        for candidate in range(8):
            trial = _Canvas(version)
            trial.draw_functions()
            trial.place_data(codewords, candidate)
            trial.draw_format(candidate)
            score = trial.penalty()
            if best is None or score < best[0]:
                best = (score, trial)
        return [row[:] for row in best[1].dark]
    if not 0 <= int(mask) <= 7:
        raise ValueError("mask must be 0-7")
    canvas.place_data(codewords, int(mask))
    canvas.draw_format(int(mask))
    return canvas.dark


def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data +
            struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def matrix_to_png(matrix, scale=6, border=4):
    """Encode a QR matrix as an 8-bit greyscale PNG (no dependencies)."""
    n = len(matrix)
    width = (n + 2 * border) * scale
    white_row = b"\x00" + b"\xff" * width
    raw = bytearray(white_row * (border * scale))
    for row in matrix:
        quiet = b"\xff" * (border * scale)
        line = bytearray(b"\x00") + quiet
        for cell in row:
            line += (b"\x00" if cell else b"\xff") * scale
        line += quiet
        raw += line * scale
    raw += white_row * (border * scale)
    ihdr = struct.pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" +
            _png_chunk(b"IHDR", ihdr) +
            _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            _png_chunk(b"IEND", b""))


def make_qr_png(text, scale=6, border=4):
    """Return (png_bytes, modules) for text."""
    matrix = make_qr_matrix(text)
    return matrix_to_png(matrix, scale=scale, border=border), len(matrix)


def make_share_png(text):
    """Large, white-bordered QR PNG for Telegram sendPhoto.

    At scale 11 and border 6 even the largest supported QR (version 20,
    97 modules) stays 1199 px wide, under Telegram's 1280 px photo limit,
    so the whole code is shown in chat without being resized or cropped.
    """
    return make_qr_png(text, scale=PHOTO_SCALE, border=PHOTO_BORDER)
