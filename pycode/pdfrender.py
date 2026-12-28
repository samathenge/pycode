"""Turn pages of a PDF into JPEG images, in a separate process.

PDFium is not thread-safe, and a PDF is untrusted: a small file can declare a huge page or unpack into gigabytes. So the
rendering runs in a child process, which can be killed when it takes too long (a thread cannot), has a memory limit on
Linux and Windows, and caps the pixel size of every page. pypdfium2 is imported only in that child. Rendering draws the
page only: the child never initialises PDFium's form environment, so no document script runs, and nothing follows links.

The child is this same file, run as a script. Request on stdin: JSON {"path", "pages"}. Reply on stdout: for each
rendered page an 8-byte header (page number, length) and the JPEG bytes, written as soon as it is ready, so a timeout or
crash on a later page keeps the earlier ones. Images go through the pipe only; no temporary files are written.
"""
import json
import math
import os
import struct
import subprocess
import sys

MAX_SIDE = 1600                        # pixels, longer side
MAX_PIXELS = 2_000_000
MAX_SCALE = 4.0                        # small pages are not blown up without limit
MAX_JPEG_BYTES = 1_500_000             # per page
MAX_MEMORY = 1536 * 1024 * 1024        # child process
TIMEOUT = 30.0                         # seconds for all pages of one call
EXIT_NO_LIBRARY = 3
_HEADER = struct.Struct(">II")


def scale_for(width, height):
    """The render scale for a page of this size in points, or None when the size is unusable."""
    if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
        return None
    return min(MAX_SCALE, MAX_SIDE / max(width, height), math.sqrt(MAX_PIXELS / width / height))


# -- parent side ----------------------------------------------------------------------------
def _parse(data, wanted):
    out, at = {}, 0
    while at + _HEADER.size <= len(data):
        number, length = _HEADER.unpack_from(data, at)
        at += _HEADER.size
        if number not in wanted or length > MAX_JPEG_BYTES or at + length > len(data):
            break
        out[number] = data[at:at + length]
        at += length
    return out


def render(path, pages):
    """({page number: JPEG bytes}, problem or ""). Never raises except KeyboardInterrupt; the child never outlives the call."""
    from . import keyguard       # here, not at the top: the child runs this file as a plain script
    script = os.path.abspath(__file__)
    try:
        child = subprocess.Popen([sys.executable, script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, cwd=os.path.dirname(script),
                                 env=keyguard.child_env())
    except OSError as e:
        return {}, f"the renderer could not be started ({type(e).__name__})"
    problem = ""
    try:
        request = json.dumps({"path": os.path.abspath(str(path)), "pages": list(pages)}).encode("ascii")
        try:
            data, _ = child.communicate(request, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            child.kill()
            data, _ = child.communicate()
            problem = f"rendering took longer than {TIMEOUT:g} seconds and was stopped"
    finally:
        if child.poll() is None:            # Ctrl-C or any other way out
            child.kill()
            child.wait()
    got = _parse(data or b"", set(pages))
    if not problem and len(got) < len(set(pages)):
        if child.returncode == EXIT_NO_LIBRARY:
            from .errors import repair_hint
            problem = f"pypdfium2 could not be imported, so this install is broken or partial. {repair_hint('pypdfium2')}"
        else:
            problem = "some pages could not be rendered (damaged, too complex, or too large for the memory limit)"
    return got, problem


# -- child side -----------------------------------------------------------------------------
def _limit_memory():
    """Best effort: an address-space limit on Unix, a job object on Windows."""
    try:
        if os.name == "nt":
            _limit_memory_windows()
        else:
            import resource
            _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            limit = MAX_MEMORY if hard == resource.RLIM_INFINITY else min(MAX_MEMORY, hard)
            resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except Exception:          # not every system allows it (macOS); the time and pixel limits still apply
        pass


def _limit_memory_windows():
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x100          # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = MAX_MEMORY
    if job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):     # 9: extended limits
        k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())


def _jpeg(image):
    import io
    for quality in (85, 70, 50, 30):
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=quality)
        if buf.tell() <= MAX_JPEG_BYTES:
            return buf.getvalue()
    return None


def _main():
    here = os.path.dirname(os.path.abspath(__file__))
    # pycode's own modules must not shadow anything the libraries import
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != here]
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)                       # anything a library prints goes to stderr, not into the image stream
    request = json.loads(sys.stdin.buffer.read())
    _limit_memory()
    try:
        import pypdfium2 as pdfium
        import PIL.Image  # noqa: F401  (to_pil needs it)
    except ImportError:
        return EXIT_NO_LIBRARY
    pdf = pdfium.PdfDocument(request["path"])
    for number in request["pages"]:
        try:
            page = pdf[number - 1]
            scale = scale_for(*page.get_size())
            if scale is None:
                continue
            data = _jpeg(page.render(scale=scale).to_pil().convert("RGB"))
            page.close()
        except Exception:
            continue
        if data:
            out.write(_HEADER.pack(number, len(data)) + data)
            out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
