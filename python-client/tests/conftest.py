"""Shared pytest fixtures: a client window connected to a fake meter.

pytest loads this file automatically before the tests in this folder.
"""
import os
import sys
import tempfile
import time

import pytest

from client_loader import load_client       # also switches Qt to offscreen mode
from fake_meter import PORT_NAME, FakeMeter, fake_comports

from PySide6.QtWidgets import QApplication, QMessageBox

TIMEOUT_S = 5


@pytest.fixture(scope="session")
def qapp():
    """One QApplication for the whole test run; Qt allows only one."""
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="session")
def client():
    """The client's classes: MainWindow, SerialWorker and MonitorWorker."""
    return load_client()


@pytest.fixture
def fake_meter(monkeypatch):
    """Replaces the serial port with FakeMeter for one test."""
    FakeMeter.reset()
    monkeypatch.setattr("serial.Serial", FakeMeter)
    monkeypatch.setattr("serial.tools.list_ports.comports", fake_comports)
    return FakeMeter


class Gui:
    """A client window plus helpers to drive it and check its state."""

    def __init__(self, qapp, window):
        self.qapp = qapp
        self.window = window
        self.boxes = []          # (kind, text) of every message box shown
        self.slot_errors = []    # exceptions raised inside Qt slots

    def process_events(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.qapp.processEvents()
            time.sleep(0.005)

    def wait_until(self, condition, message="condition not met"):
        end = time.monotonic() + TIMEOUT_S
        while time.monotonic() < end:
            self.qapp.processEvents()
            if condition():
                return
            time.sleep(0.005)
        pytest.fail(f"Timed out after {TIMEOUT_S} s: {message}")

    def wait_until_stopped(self, message="measurement did not stop"):
        self.wait_until(lambda: self.window.worker is None, message)

    def assert_idle(self):
        """The measurement is over and the controls are usable again."""
        w = self.window
        assert w.worker is None
        assert not w.busy_measuring
        assert w.start_button.isEnabled()
        assert not w.reset_button.isEnabled()
        assert w.port_cbx.isEnabled()
        assert self.slot_errors == [], "an exception was raised inside a Qt slot"

    def start_monitoring(self):
        self.window.save_checkbox.setChecked(False)
        self.window.start_button.click()
        self.wait_until(lambda: FakeMeter.commands, "client never sent a setting command")

    def start_logging(self, count, rate="5000 sps"):
        path = os.path.join(tempfile.mkdtemp(), "log.csv")
        w = self.window
        w.save_checkbox.setChecked(True)
        w.save_file = path
        w.file_lineedit.setText(path)
        w.max_lineedit.setText(str(count))
        w.sr_cbx.setCurrentText(rate)
        assert w.sr_cbx.currentText() == rate, f"no sampling rate item {rate!r}"
        w.start_button.click()
        return path


@pytest.fixture
def gui(qapp, client, fake_meter, monkeypatch):
    """A client window with the fake meter selected, ready to press Start."""
    window = client.MainWindow()
    g = Gui(qapp, window)

    def record_box(kind):
        def record(*args, **kwargs):
            g.boxes.append((kind, args[2] if len(args) > 2 else ""))
        return record

    monkeypatch.setattr(QMessageBox, "critical", record_box("critical"))
    monkeypatch.setattr(QMessageBox, "warning", record_box("warning"))
    # Qt prints exceptions from slots instead of raising them, so collect them here
    monkeypatch.setattr(sys, "excepthook", lambda *exc: g.slot_errors.append(exc[1]))

    window.show()
    window.update_things()                  # fill in the port list now, not after 1 s
    assert window.port_list == [PORT_NAME]
    window.port_cbx.setCurrentIndex(0)

    yield g

    # clean-up: stop any measurement still running, then close the window
    if window.worker and window.reset_button.isEnabled():
        window.reset_button.click()
        g.wait_until_stopped()
    window.timer.stop()
    window.close()
    window.deleteLater()
    g.process_events(0.05)
