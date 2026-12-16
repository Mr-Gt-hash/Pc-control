"""Pure-Python ISO/IEC 18004 QR Code (Byte mode, EC Level L) SVG generator."""

from __future__ import annotations

# Version capacities (Version 1..6, EC Level L, Byte mode: max bytes, total codewords, ec codewords)
_VERSIONS = [
    (1, 17, 26, 7, []),
    (2, 32, 44, 10, [6, 18]),
    (3, 53, 70, 15, [6, 22]),
    (4, 78, 100, 20, [6, 26]),
    (5, 106, 134, 26, [6, 30]),
    (6, 134, 172, 18, [6, 34]),  # Version 6-L uses 2 blocks of 68 data + 18 EC each
]

# Precompute GF(256) log/antilog tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(ec_len: int) -> list[int]:
    poly = [1]
    for i in range(ec_len):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _encode_bits(payload: bytes, ver: int, total_cw: int, ec_cw: int) -> list[int]:
    data_cw = total_cw - ec_cw if ver < 6 else 136
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8)
    for b in payload:
        push(b, 8)
    # Terminator
    rem = data_cw * 8 - len(bits)
    push(0, min(4, rem))
    while len(bits) % 8 != 0:
        bits.append(0)
    pad = [0xEC, 0x11]
    pi = 0
    while len(bits) < data_cw * 8:
        push(pad[pi % 2], 8)
        pi += 1

    cw = [int("".join(str(b) for b in bits[i : i + 8]), 2) for i in range(0, len(bits), 8)]

    if ver < 6:
        ec = _rs_encode(cw, ec_cw)
        all_cw = cw + ec
    else:
        b1, b2 = cw[:68], cw[68:]
        ec1, ec2 = _rs_encode(b1, ec_cw), _rs_encode(b2, ec_cw)
        all_cw = []
        for i in range(68):
            all_cw.extend((b1[i], b2[i]))
        for i in range(ec_cw):
            all_cw.extend((ec1[i], ec2[i]))

    out_bits: list[int] = []
    for byte in all_cw:
        for s in range(7, -1, -1):
            out_bits.append((byte >> s) & 1)
    # Remainder bits for versions 2-6 is 7
    if ver >= 2:
        out_bits.extend([0] * 7)
    return out_bits


def _build_matrix(ver: int, align_pos: list[int], data_bits: list[int]) -> list[list[int]]:
    size = ver * 4 + 17
    mat = [[-1] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: int) -> None:
        mat[r][c] = val
        reserved[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_mod(r, c, 1 if (in_outer and (on_border or in_inner)) else 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for i in range(8, size - 8):
        set_mod(6, i, 1 if i % 2 == 0 else 0)
        set_mod(i, 6, 1 if i % 2 == 0 else 0)

    set_mod(4 * ver + 9, 8, 1)  # Dark module

    for r in align_pos:
        for c in align_pos:
            if reserved[r][c]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                    set_mod(r + dr, c + dc, val)

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits in zigzag
    bit_idx = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    mat[row][c] = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                    bit_idx += 1
        up = not up
        col -= 2

    # Apply mask 0 ((row + col) % 2 == 0) + format info for EC=L (01), mask=000 -> 111011111000100
    fmt = [int(ch) for ch in "111011111000100"]
    for r in range(size):
        for c in range(size):
            if not reserved[r][c] and (r + c) % 2 == 0:
                mat[r][c] ^= 1

    # Format bits around top-left, top-right, bottom-left
    tl_coords = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for i, (r, c) in enumerate(tl_coords):
        mat[r][c] = fmt[i]
    for i in range(7):
        mat[size - 1 - i][8] = fmt[i]
    for i in range(8):
        mat[8][size - 8 + i] = fmt[7 + i]

    return mat


def generate_qr_svg(text: str, module_px: int = 6, border: int = 3) -> str:
    """Generate a crisp standalone SVG QR code for a URL or short string."""
    payload = text.encode("utf-8")
    chosen = None
    for ver, cap, total_cw, ec_cw, align in _VERSIONS:
        if len(payload) <= cap:
            chosen = (ver, total_cw, ec_cw, align)
            break
    if chosen is None:
        raise ValueError(f"QR payload too long ({len(payload)} bytes; max 134)")

    ver, total_cw, ec_cw, align = chosen
    bits = _encode_bits(payload, ver, total_cw, ec_cw)
    matrix = _build_matrix(ver, align, bits)
    n = len(matrix)
    dim = (n + border * 2) * module_px

    rects: list[str] = []
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                x = (c + border) * module_px
                y = (r + border) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}"/>')

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#0b101b">{"".join(rects)}</g></svg>'
    )
