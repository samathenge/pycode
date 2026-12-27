"""A buffer for process output that can't grow without limit: the start and the end are kept, the middle is dropped and
counted."""
import threading

HEAD_MAX = 100_000      # bytes kept from the start
TAIL_MAX = 100_000      # bytes kept from the end


class HeadTail:
    def __init__(self, head=HEAD_MAX, tail=TAIL_MAX):
        self.head_max, self.tail_max = head, tail
        self._lock = threading.Lock()
        self._reset()

    def _reset(self):
        self._head, self._tail, self.dropped = bytearray(), bytearray(), 0

    def add(self, data):
        with self._lock:
            room = self.head_max - len(self._head)
            if room > 0:
                self._head += data[:room]
                data = data[room:]
            self._tail += data
            extra = len(self._tail) - self.tail_max
            if extra > 0:
                del self._tail[:extra]
                self.dropped += extra

    def take(self, reset=False):
        """The kept bytes, with a marker where the middle was dropped. reset=True empties the buffer."""
        with self._lock:
            if not self.dropped:
                out = bytes(self._head + self._tail)
            else:
                out = bytes(self._head) + f"\n[... {self.dropped} bytes of output dropped ...]\n".encode() + bytes(self._tail)
            if reset:
                self._reset()
        return out
