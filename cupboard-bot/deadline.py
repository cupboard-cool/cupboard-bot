"""Wait for UTC deadlines with an interruptible shutdown signal."""

import ctypes
import errno
import os
import sys
import time
from ctypes import wintypes
from select import select
from threading import Event
from types import TracebackType
from typing import Self


class DeadlineWait:
    """Provide a portable wait that periodically checks the wall clock."""

    CLOCK_CHECK_SECONDS = 30

    def __init__(self) -> None:
        self._stop = Event()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def stopped(self) -> bool:
        """Return whether shutdown has been requested."""
        return self._stop.is_set()

    def stop(self) -> None:
        """Request shutdown and wake the scheduler."""
        if not self.stopped():
            self._stop.set()
            self._wake()

    def wait(self, deadline: float) -> bool:
        """Return true for shutdown or false to recheck the deadline."""
        remaining = max(0, deadline - time.time())
        return self._stop.wait(min(self.CLOCK_CHECK_SECONDS, remaining))

    def _wake(self) -> None:
        pass

    def close(self) -> None:
        """Release any system resources held by the wait."""


class LinuxDeadline(DeadlineWait):
    """Wait on a Linux wall-clock timer and a shutdown pipe."""

    def __init__(self) -> None:
        super().__init__()
        self.timer = os.timerfd_create(
            time.CLOCK_REALTIME, flags=os.TFD_NONBLOCK
        )

        try:
            self.read_stop, self.write_stop = os.pipe()
        except OSError:
            os.close(self.timer)
            raise

    def wait(self, deadline: float) -> bool:
        if self.stopped() or deadline <= time.time():
            return self.stopped()

        flags = os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET
        try:
            os.timerfd_settime(self.timer, flags=flags, initial=deadline)
        except OSError as error:
            if error.errno == errno.ECANCELED:
                # The wall clock changed. Let the scheduler check again.
                return self.stopped()
            raise

        ready, _, _ = select((self.read_stop, self.timer), (), ())
        if self.read_stop in ready:
            return True

        try:
            # Reading the timer consumes its 64-bit expiration count.
            os.read(self.timer, 8)
        except OSError as error:
            if error.errno not in (errno.ECANCELED, errno.EAGAIN):
                raise
        return self.stopped()

    def _wake(self) -> None:
        os.write(self.write_stop, b'\x00')

    def close(self) -> None:
        for fd in (self.timer, self.read_stop, self.write_stop):
            os.close(fd)


class WindowsDeadline(DeadlineWait):
    """Wait on a Windows wall-clock timer and a shutdown event."""

    # Windows absolute timers use 100 ns ticks since January 1, 1601.
    FILETIME_UNIX_EPOCH = 116_444_736_000_000_000
    FILETIME_TICKS_PER_SECOND = 10_000_000
    INFINITE = 0xFFFFFFFF
    STOP_EVENT_INDEX = 0
    TIMER_EVENT_INDEX = 1

    def __init__(self) -> None:
        super().__init__()
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)

        create_timer = kernel.CreateWaitableTimerW
        create_timer.argtypes = [
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        ]
        create_timer.restype = wintypes.HANDLE

        create_event = kernel.CreateEventW
        create_event.argtypes = [
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        ]
        create_event.restype = wintypes.HANDLE

        self.set_timer = kernel.SetWaitableTimer
        self.set_timer.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_longlong),
            wintypes.LONG,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.BOOL,
        ]
        self.set_event = kernel.SetEvent
        self.set_event.argtypes = [wintypes.HANDLE]

        self.wait_multiple = kernel.WaitForMultipleObjects
        self.wait_multiple.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self.wait_multiple.restype = wintypes.DWORD

        self.close_handle = kernel.CloseHandle
        self.close_handle.argtypes = [wintypes.HANDLE]

        self.event = create_event(None, True, False, None)
        if not self.event:
            raise ctypes.WinError(ctypes.get_last_error())
        self.timer = create_timer(None, False, None)
        if not self.timer:
            error = ctypes.WinError(ctypes.get_last_error())
            self.close_handle(self.event)
            raise error
        self.handles = (wintypes.HANDLE * 2)(self.event, self.timer)

    def wait(self, deadline: float) -> bool:
        if self.stopped() or deadline <= time.time():
            return self.stopped()

        ticks = int(deadline * self.FILETIME_TICKS_PER_SECOND)
        due = ctypes.c_longlong(self.FILETIME_UNIX_EPOCH + ticks)
        if not self.set_timer(
            self.timer, ctypes.byref(due), 0, None, None, False
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        # The stop event is first so it wins if both handles are signaled.
        result = self.wait_multiple(2, self.handles, False, self.INFINITE)
        if result not in (self.STOP_EVENT_INDEX, self.TIMER_EVENT_INDEX):
            raise ctypes.WinError(ctypes.get_last_error())
        return result == self.STOP_EVENT_INDEX or self.stopped()

    def _wake(self) -> None:
        if not self.set_event(self.event):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self) -> None:
        self.close_handle(self.timer)
        self.close_handle(self.event)


def create_timer() -> DeadlineWait:
    """Select the system timer available for this platform."""
    if sys.platform == 'win32':
        return WindowsDeadline()
    if sys.platform == 'linux':
        return LinuxDeadline()
    return DeadlineWait()
