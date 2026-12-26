"""A fake serial port that behaves like the meter, for testing without hardware."""
import serial

FRAME_SIZE = 12     # uint32 time, 3 x int16 field, 2 bytes padding
BATCH_SIZE = 64     # frames per USB batch

PORT_NAME = "/dev/fake-meter"


def fake_comports():
    """Replacement for serial.tools.list_ports.comports()."""
    return [(PORT_NAME, "Fake gauss meter", "USB VID:PID=0000:0000")]


class FakeMeter:
    """Replacement for serial.Serial.

    It answers the "H" setting command with b"D", then sends the requested
    number of frames in batches, like the firmware. Class attributes let a
    test control or inspect it:

    - unplugged: set to "serial" or "termios" to make the port fail the way
      an unplugged device can.
    - fail_to_open: raise when the client opens the port.
    - unplug_after: the port fails after this many frames.
    - silent: never answer the setting command.
    - stall_after: stop sending after this many frames, like a meter whose
      last batch never arrives.
    - gaps: {frame number: us}, extra time before that frame, like a meter
      that lost samples because the computer stopped reading.
    - start_time_us: time of the first frame.
    - ready_limit: at most this many bytes are ready at once, and more come only
      after they are read, like a Linux port after a stall.
    - commands: every setting command the client sent.
    - stop_count: how many times the client sent the stop command.
    """
    unplugged = None
    unplug_after = None
    fail_to_open = False
    silent = False
    stall_after = None
    gaps = {}
    start_time_us = 0
    ready_limit = None
    commands = []
    stop_count = 0

    @classmethod
    def reset(cls):
        cls.unplugged = None
        cls.unplug_after = None
        cls.fail_to_open = False
        cls.silent = False
        cls.stall_after = None
        cls.gaps = {}
        cls.start_time_us = 0
        cls.ready_limit = None
        cls.commands = []
        cls.stop_count = 0

    def __init__(self, port=None, baudrate=115200, timeout=None, **kwargs):
        if self.fail_to_open:
            raise serial.SerialException(f"could not open port {port}: simulated failure")
        self.port = port
        self.is_open = True
        self._buffer = b""
        self._frames_left = 0
        self._time_us = 0
        self._frames_sent = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _check_plugged_in(self):
        all_read = self.unplug_after is not None and self._frames_sent >= self.unplug_after and not self._buffer
        if self.unplugged == "serial" or all_read:
            raise serial.SerialException("write failed: [Errno 5] Input/output error")

    def reset_input_buffer(self):
        if self.unplugged == "termios":
            # pyserial on Linux lets termios.error through from tcflush
            import termios
            raise termios.error(5, "Input/output error")
        self._buffer = b""

    def write(self, data):
        self._check_plugged_in()
        if data[:1] == b"H":
            FakeMeter.commands.append(bytes(data))
            self._frames_left = int.from_bytes(data[3:7], "little")
            self._time_us = self.start_time_us
            self._frames_sent = 0
            self._buffer = b"" if self.silent else b"D"
            if self.silent:
                self._frames_left = 0
        elif data[:1] == b"S":
            FakeMeter.stop_count += 1
            self._frames_left = 0
            self._buffer = b""
        return len(data)

    def _fill(self):
        # create the next batch only when it's needed, so long measurements stay cheap
        if self._buffer[1:] or not self._frames_left:
            return
        if self.stall_after is not None and self._frames_sent >= self.stall_after:
            return
        count = min(BATCH_SIZE, self._frames_left)
        batch = bytearray([count])
        for i in range(count):
            self._time_us += self.gaps.get(self._frames_sent + i, 0)
            batch += (self._time_us & 0xFFFFFFFF).to_bytes(4, "little")
            for raw in (100, -100, 0):          # Bx, By, Bz in raw counts
                batch += raw.to_bytes(2, "little", signed=True)
            batch += bytes(2)                    # padding
            self._time_us += 200
        self._frames_left -= count
        self._frames_sent += count
        self._buffer += bytes(batch)

    @property
    def in_waiting(self):
        self._check_plugged_in()
        self._fill()
        return len(self._buffer[:self.ready_limit])

    def read(self, size=1):
        self._check_plugged_in()
        self._fill()
        if self.ready_limit is not None:
            size = min(size, self.ready_limit)
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def close(self):
        self.is_open = False
