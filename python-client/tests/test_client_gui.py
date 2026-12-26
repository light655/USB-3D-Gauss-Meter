"""Tests of the client's measurement flow, using a fake meter instead of hardware.

Run from the python-client folder with:
    python -m pytest

The fixtures (gui, fake_meter) are defined in conftest.py.
"""
import csv
import sys

import pytest


# monitoring --------------------------------------------------------------

def test_reset_stops_monitoring(gui):
    gui.start_monitoring()
    assert gui.window.reset_button.isEnabled()

    gui.window.reset_button.click()
    gui.wait_until_stopped()

    gui.assert_idle()
    assert gui.boxes == []


@pytest.mark.parametrize("how", [
    "serial",
    pytest.param("termios", marks=pytest.mark.skipif(
        not sys.platform.startswith("linux"), reason="termios error is Linux-specific")),
])
def test_unplug_shows_error_and_recovers(gui, fake_meter, how):
    gui.start_monitoring()
    gui.process_events(0.3)

    fake_meter.unplugged = how
    gui.wait_until(lambda: gui.boxes or gui.slot_errors,
                   "no error box after the meter was unplugged")
    gui.wait_until(lambda: gui.window.worker is None or gui.slot_errors,
                   "monitoring did not stop after the meter was unplugged")

    assert len(gui.boxes) == 1
    assert "Lost connection" in gui.boxes[0][1]
    gui.assert_idle()

    # Reset must do nothing harmful afterwards, and Start must work again
    gui.window.reset_button.click()
    fake_meter.unplugged = None
    fake_meter.commands.clear()
    gui.start_monitoring()
    assert gui.window.worker is not None


def test_port_that_cannot_be_opened(gui, fake_meter):
    fake_meter.fail_to_open = True
    gui.window.save_checkbox.setChecked(False)
    gui.window.start_button.click()

    gui.wait_until_stopped("client did not give up")
    assert len(gui.boxes) == 1
    assert "Failed to open port" in gui.boxes[0][1]
    gui.assert_idle()


def test_reset_keeps_logging_controls_disabled(gui):
    """In monitoring mode, the logging-only controls should stay disabled after Reset."""
    gui.start_monitoring()
    gui.window.reset_button.click()
    gui.wait_until_stopped()

    assert not gui.window.sr_cbx.isEnabled()
    assert not gui.window.file_lineedit.isEnabled()


# measuring range ---------------------------------------------------------

# Range text, the code the firmware expects for it, and the real range in mT.
# In the firmware, code 1 selects 300 mT and code 2 selects 150 mT.
RANGE_CASES = [("75mT", 0, 75), ("150mT", 2, 150), ("300mT", 1, 300)]


@pytest.mark.parametrize("text, code, full_scale", RANGE_CASES)
def test_logging_range(gui, fake_meter, text, code, full_scale):
    """Regression test: the 150 mT and 300 mT ranges used to be swapped."""
    gui.window.range_cbx.setCurrentText(text)
    path = gui.start_logging(count=10)
    gui.wait_until_stopped("logging did not finish")

    assert fake_meter.commands[0][2] == code
    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    assert rows[1][1] == f"{100 * full_scale / 32768:.2f}"      # the fake meter sends 100 counts


@pytest.mark.parametrize("text, code, full_scale", RANGE_CASES)
def test_monitoring_range(gui, fake_meter, text, code, full_scale):
    """Regression test: the 150 mT and 300 mT ranges used to be swapped."""
    gui.window.range_cbx.setCurrentText(text)
    gui.start_monitoring()
    samples = []
    gui.window.worker.clock.connect(samples.append)
    gui.wait_until(lambda: samples, "no sample arrived")

    assert fake_meter.commands[0][2] == code
    assert samples[0][0] == pytest.approx(100 * full_scale / 32768)


# logging -----------------------------------------------------------------

def test_logging_writes_every_sample(gui):
    path = gui.start_logging(count=200)
    gui.wait_until_stopped("logging did not finish")
    gui.assert_idle()
    assert gui.boxes == []

    with open(path, newline="") as f:
        rows = list(csv.reader(f))
    assert rows[0] == ["time", "Bx", "By", "Bz"]
    assert len(rows) - 1 == 200
    assert rows[1] == ["0", "0.23", "-0.23", "0.00"]     # 100 counts at 75 mT range
    assert rows[-1][0] == str(199 * 200)


def test_first_measurement_sends_selected_rate(gui, fake_meter):
    """Regression test: the first measurement used to send 2500 sps for 5000 sps."""
    gui.start_logging(count=10, rate="5000 sps")
    gui.wait_until_stopped()

    assert fake_meter.commands[0][:2] == b"H\x01"


def test_monitoring_requests_slowest_rate(gui, fake_meter):
    """Monitoring always uses the slowest, least noisy rate (code 5, 312.5 sps)."""
    gui.start_monitoring()

    assert fake_meter.commands[0][:2] == b"H\x05"


def test_reset_stops_logging(gui, fake_meter):
    gui.start_logging(count=10_000_000)
    gui.wait_until(lambda: fake_meter.commands, "client never sent a setting command")
    gui.process_events(0.2)

    gui.window.reset_button.click()
    gui.wait_until_stopped("logging did not stop")
    gui.assert_idle()


def test_stalled_logging_saves_what_arrived(gui, client, fake_meter, monkeypatch):
    """The last batch once never arrived from a real meter, and the client waited forever."""
    monkeypatch.setattr(client.SerialWorker, "data_timeout_s", 0.3)
    fake_meter.stall_after = 960
    path = gui.start_logging(count=1000)
    gui.wait_until_stopped("logging did not give up")
    gui.wait_until(lambda: gui.boxes, "no error box")

    gui.assert_idle()
    assert len(gui.boxes) == 1
    assert "960 of 1000" in gui.boxes[0][1]
    assert fake_meter.stop_count == 1       # don't leave the meter measuring
    with open(path, newline="") as f:
        assert len(list(csv.reader(f))) - 1 == 960

    # the next run must work without a reset
    fake_meter.stall_after = None
    gui.boxes.clear()
    gui.start_logging(count=100)
    gui.wait_until_stopped("logging did not finish")
    assert gui.boxes == []


def test_unplug_while_logging_saves_what_arrived(gui, fake_meter):
    """Regression test: up to 639 samples used to be lost when the meter was unplugged."""
    fake_meter.unplug_after = 960           # not a multiple of the 640 samples written at once
    path = gui.start_logging(count=5000)
    gui.wait_until_stopped("logging did not stop")
    gui.wait_until(lambda: gui.boxes, "no error box")
    gui.process_events(0.1)

    gui.assert_idle()
    assert len(gui.boxes) == 1
    assert "Lost connection" in gui.boxes[0][1]
    assert "960 of 5000" in gui.boxes[0][1]
    with open(path, newline="") as f:
        rows = list(csv.reader(f))[1:]
    assert [int(row[0]) for row in rows] == [i * 200 for i in range(960)]       # all, once, in order

    # the next run must work without a reset
    fake_meter.unplug_after = None
    gui.boxes.clear()
    gui.start_logging(count=100)
    gui.wait_until_stopped("logging did not finish")
    assert gui.boxes == []


def test_logging_to_port_that_cannot_be_opened(gui, fake_meter):
    fake_meter.fail_to_open = True
    gui.start_logging(count=100)
    gui.wait_until_stopped("logging did not give up")
    gui.wait_until(lambda: gui.boxes, "no error box")

    gui.assert_idle()
    assert len(gui.boxes) == 1
    assert "check port selection" in gui.boxes[0][1]


def test_logging_from_silent_device(gui, client, fake_meter, monkeypatch):
    """A device that never answers, such as a wrong port, must not hang the client."""
    monkeypatch.setattr(client.SerialWorker, "data_timeout_s", 0.3)
    fake_meter.silent = True
    gui.start_logging(count=100)
    gui.wait_until_stopped("logging did not give up")
    gui.wait_until(lambda: gui.boxes, "no error box")

    gui.assert_idle()
    assert len(gui.boxes) == 1
    assert "didn't respond" in gui.boxes[0][1]


@pytest.mark.parametrize("gaps, messages", [
    ({100: 200}, ["Samples were lost at 0.020 s (about 1)"]),
    ({100: 200, 150: 2_000_000}, ["Samples were lost at 0.020 s (about 1)",
                                  "Samples were lost in 2 places (about 10001 in total). The first was at 0.020 s"]),
])
def test_lost_samples_show_an_error(gui, fake_meter, gaps, messages):
    """The meter loses samples when the computer stops reading for too long."""
    fake_meter.gaps = gaps
    path = gui.start_logging(count=200)
    gui.wait_until_stopped("logging did not finish")
    gui.wait_until(lambda: len(gui.boxes) >= len(messages), "missing error box")
    gui.process_events(0.1)

    gui.assert_idle()
    assert len(gui.boxes) == len(messages)      # not one per gap
    for (kind, text), message in zip(gui.boxes, messages):
        assert kind == "critical"
        assert message in text
    with open(path, newline="") as f:
        assert len(list(csv.reader(f))) - 1 == 200      # everything that arrived is saved

    # the next run starts from zero
    fake_meter.gaps = {}
    gui.boxes.clear()
    gui.start_logging(count=100)
    gui.wait_until_stopped("logging did not finish")
    assert gui.boxes == []


def test_lost_samples_are_reported_while_logging(gui, fake_meter):
    """The error must not wait for the end of the run, and must not stop it."""
    fake_meter.gaps = {100: 200}
    gui.start_logging(count=10_000_000)
    gui.wait_until(lambda: gui.boxes, "no error box during the run")
    assert gui.window.busy_measuring

    gui.window.reset_button.click()
    gui.wait_until_stopped("logging did not stop")
    gui.process_events(0.1)
    gui.assert_idle()
    assert len(gui.boxes) == 1


@pytest.mark.parametrize("gaps, start_time_us", [
    ({100: 80}, 0),                     # a late timestamp, like the jitter of older firmware
    ({}, 2**32 - 10_000),               # the 32-bit time wraps during the run
])
def test_no_false_lost_sample_error(gui, fake_meter, gaps, start_time_us):
    fake_meter.gaps = gaps
    fake_meter.start_time_us = start_time_us
    gui.start_logging(count=200)
    gui.wait_until_stopped("logging did not finish")
    gui.process_events(0.1)

    assert gui.boxes == []


def test_logging_reads_partial_batches(gui, client, fake_meter, monkeypatch):
    """Regression test: after a freeze, the client used to wait forever for a whole batch to be ready."""
    monkeypatch.setattr(client.SerialWorker, "data_timeout_s", 0.3)
    fake_meter.ready_limit = 384
    path = gui.start_logging(count=200)
    gui.wait_until_stopped("logging did not finish")
    gui.process_events(0.1)

    assert gui.boxes == []
    with open(path, newline="") as f:
        assert len(list(csv.reader(f))) - 1 == 200
