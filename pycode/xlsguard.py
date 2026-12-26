"""Stop damaged or hostile .xls files from making xlrd use unbounded memory or time.

A parser running in a thread cannot be killed, so these have to be prevented, not timed out. Two layers:

* check_chains() follows, before xlrd does, every sector chain and directory link xlrd will follow in an OLE2 file.
  It mirrors xlrd/compdoc.py (including its 512-byte header offset for every sector size), not the specification.
* harden() changes the places in xlrd's record parser where a few bytes can ask for gigabytes. These apply to raw
  BIFF files (no OLE2 container) just as much as to OLE2 ones.
"""
import struct

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
MAX_4W_SHEETS = 64          # sheets in an Excel 4 workspace, which xlrd loads all at once
_keep = [100, 30]           # rows and columns of cell data that are kept; set by harden()


class Damaged(ValueError):
    pass


def _need(ok):
    if not ok:
        raise Damaged


def _chain(table, start, limit, used):
    """The sectors of one chain. Every one is in range and new, and the chain ends with the end marker."""
    out, s = [], start
    while s >= 0:
        _need(s < limit and s < len(table) and s not in used)
        used.add(s)
        out.append(s)
        s = table[s]
    _need(s == -2)
    return out


def _check(data):
    ssz, sssz = struct.unpack_from("<HH", data, 30)
    ssz = 9 if ssz > 20 else ssz
    sssz = 6 if sssz > ssz else sssz
    size, short = 1 << ssz, 1 << sssz
    total = len(data) - 512
    _need(size >= 128 and total > 0)
    count = (total + size - 1) // size

    def sector(n):
        return data[512 + size * n:512 + size * (n + 1)]

    def ids(n):
        return struct.unpack(f"<{size // 4}i", sector(n))

    _, dir_start, _, min_std, ssat_start, ssat_count, msat_start, msat_count = struct.unpack_from("<8i", data, 44)
    used = set()                                  # like xlrd, no sector may belong to two structures
    msat = list(struct.unpack_from("<109i", data, 76))
    if not (msat_count == 0 and msat_start in (-2, -1, 0)):
        s = msat_start
        while s not in (-2, -1, -4):
            _need(0 <= s < count and s not in used)
            used.add(s)
            msat.extend(ids(s))
            s = msat.pop()
    sat, truncated = [], False
    for s in msat:
        if s in (-1, -2):
            continue
        if s >= count:
            truncated = True
            continue
        _need(s >= 0 and s not in used)
        used.add(s)
        sat.extend(ids(s))
    if truncated:
        sat[count:] = [-5] * len(sat[count:])

    directory = b"".join(sector(s) for s in _chain(sat, dir_start, count, used))
    entries = []
    for at in range(0, len(directory), 128):
        e = directory[at:at + 128]
        _need(len(e) >= 124)
        length, etype, _, left, right, child = struct.unpack_from("<HBBiii", e, 64)
        name = e[:max(0, length - 2)].decode("utf-16-le", "replace")
        entries.append((name.lower(), etype, left, right, child, *struct.unpack_from("<ii", e, 116)))
    _need(entries and entries[0][1] == 5)

    # The directory tree. xlrd walks it recursively with no memory of where it has been, so links that loop or share
    # nodes multiply the work without limit. A little repetition is harmless; more than that is refused.
    top, todo, visits = [], [(False, 0, entries[0][4])], 0
    while todo:
        add, parent, node = todo.pop()
        if add:
            if parent == 0:
                top.append(node)
            continue
        if node < 0:
            continue
        visits += 1
        _need(node < len(entries) and visits <= 2 * len(entries))
        _, etype, left, right, child = entries[node][:5]
        if etype == 1:
            todo.append((False, node, child))
        todo += [(False, parent, right), (True, parent, node), (False, parent, left)]     # popped in reverse

    mini_start, mini_size = entries[0][5:]
    mini_length, ssat = 0, []
    if mini_start >= 0 and mini_size != 0:        # the stream that holds all the small streams
        _need(0 < mini_size <= total)
        mini_length = min(mini_size, size * len(_chain(sat, mini_start, count, used)))
    if mini_size > 0:                             # its allocation table (the mini FAT)
        s, left_over = ssat_start, ssat_count
        while s >= 0 and left_over > 0:
            _need(s < count and s < len(sat) and s not in used)
            used.add(s)
            ssat.extend(ids(s))
            left_over -= 1
            s = sat[s]
        _need(left_over == 0 and s == -2)

    for wanted in ("workbook", "book"):
        found = next((entries[i] for i in top if entries[i][0] == wanted), None)
        if found is None:
            continue
        if found[1] != 2:
            return                                # xlrd refuses this itself
        start, length = found[5:]
        _need(0 <= length <= total)
        if length >= min_std:
            _chain(sat, start, count, used)
            return
        # xlrd walks a small stream's chain even when its size is 0, so it is checked whatever the size
        _chain(ssat, start, (mini_length + short - 1) // short if length else len(ssat), set())
        if length:                                # an empty stream makes xlrd go on to "Book"
            return


def check_chains(data):
    """Raise Damaged if xlrd could loop or run away while opening this OLE2 file. Raw BIFF has no chains."""
    if data[:8] != SIGNATURE or data[28:30] != b"\xfe\xff":
        return                                    # not OLE2 as far as xlrd is concerned: it stops at once
    try:
        _check(data)
    except (struct.error, IndexError):
        raise Damaged


# -- the record parser --------------------------------------------------------------------------
def _put_cell(sheet, rowx, colx, ctype, value, xf_index):
    """Replaces xlrd's grid, which is allocated out to the furthest cell: two cells can ask for 16 million slots, and
    merged ranges for 4 billion. Only the rows and columns that are shown are stored; the extent is still counted."""
    if ctype is None:
        ctype = sheet._xf_index_to_xl_type_map[xf_index]
    if not (0 <= rowx < sheet.utter_max_rows and 0 <= colx < 65536):
        raise ValueError("cell outside the sheet")
    sheet.nrows = max(sheet.nrows, rowx + 1)
    sheet.ncols = max(sheet.ncols, colx + 1)
    if rowx < _keep[0] and colx < _keep[1]:
        sheet.__dict__.setdefault("kept", {})[rowx, colx] = (ctype, value, xf_index)


def _check_strings(mod, tables, count):
    """Walk the shared string table the way xlrd will. A negative "phonetic size" moves xlrd backwards, so a few bytes
    could be read as billions of strings."""
    if count > sum(map(len, tables)) // 3:
        raise mod.XLRDError("more shared strings than the file can hold")
    at, data, pos = 0, tables[0], 8
    for _ in range(count):
        chars, options = struct.unpack("<HB", data[pos:pos + 3])
        pos += 3
        runs = extra = 0
        if options & 0x08:
            runs = struct.unpack("<H", data[pos:pos + 2])[0]
            pos += 2
        if options & 0x04:
            extra = struct.unpack("<i", data[pos:pos + 4])[0]
            pos += 4
        if extra < 0:
            raise mod.XLRDError("negative size in the shared strings")
        while True:
            wide = options & 0x01
            got = min((len(data) - pos) >> 1 if wide else len(data) - pos, chars)
            pos += got * (2 if wide else 1)
            chars -= got
            if chars <= 0:
                break
            at += 1
            data = tables[at]
            options, pos = data[0], 1
        for _ in range(runs):
            if pos == len(data):
                at += 1
                data, pos = tables[at], 0
            struct.unpack("<HH", data[pos:pos + 4])
            pos += 4
        pos += extra
        if pos >= len(data):
            pos -= len(data)
            at += 1
            if at < len(tables):
                data = tables[at]


def harden(mod, rows, cols):
    """Patch the imported xlrd module (once). Open workbooks with ragged_rows=True and read cells from sheet.kept."""
    _keep[:] = rows, cols
    sheet, book = mod.sheet, mod.book
    if getattr(book, "_pycode_hardened", False):
        return
    unpack_strings, sheet_header = book.unpack_SST_table, book.Book.handle_sheethdr

    def strings(tables, count):
        _check_strings(mod, tables, count)
        return unpack_strings(tables, count)

    def header(self, data):
        # xlrd moves on by a length taken from the file, so it can be sent back over the same records again and again
        if self._sheethdr_count >= MAX_4W_SHEETS:
            raise mod.XLRDError("too many sheets in an Excel 4 workspace")
        sheet_header(self, data)

    sheet.Sheet.put_cell_ragged = _put_cell
    sheet.Sheet.handle_hlink = sheet.Sheet.handle_quicktip = lambda self, data: None    # one entry per cell in a range
    book.Book.names_epilogue = lambda self: None      # evaluates defined names: constants can double at every step
    book.unpack_SST_table = strings
    book.Book.handle_sheethdr = header
    book._pycode_hardened = True
