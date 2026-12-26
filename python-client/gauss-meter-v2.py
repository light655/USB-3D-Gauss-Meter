import csv
import logging
import sys
import serial.tools.list_ports
import time

from PySide6.QtWidgets import QApplication, QMainWindow, QWidget, QMessageBox
from PySide6.QtWidgets import QLabel, QComboBox, QPushButton, QLCDNumber, QHBoxLayout, QVBoxLayout, QSizePolicy, QCheckBox, QLineEdit, QFileDialog
from PySide6.QtCore import QTime, QTimer, QObject, QThread, Signal, Slot, QEventLoop, QMetaObject, Qt

log = logging.getLogger("gauss-meter")

SAMPLING_RATES = {
    '10000 sps': 0,
    '5000 sps': 1,
    '2500 sps': 2,
    '1250 sps': 3,
    '625 sps': 4,
    '312.5 sps': 5
}

# nominal time between samples in us, indexed by rate code
SAMPLE_PERIODS_US = [100, 200, 400, 800, 1600, 3200]

# The firmware's range code 1 selects 300 mT and code 2 selects 150 mT.
# Don't swap them in the firmware, or this client will be wrong on meters with older firmware.
RANGES = {
    '75mT': 0,
    '150mT': 2,
    '300mT': 1
}

# mT per count, indexed by range code
RANGE_MULTIPLIERS = [75 / 32768, 300 / 32768, 150 / 32768]

class MainWindow(QMainWindow):
    port_list = []
    port_str_list = []
    port_name = None

    range = 0
    busy_setting = False
    busy_measuring = False
    error_flag = False
    error_flag_prev = False

    def __init__(self):
        super().__init__()

        self.setWindowTitle("USB Gauss Meter")

        # Serial port selection combo box
        self.port_cbx_label = QLabel(self)
        self.port_cbx_label.setText("Please select a serial device.")
        self.port_cbx = QComboBox(self)

        # Range selection combo box
        self.range_cbx_label = QLabel(self)
        self.range_cbx_label.setText("Select measurement range:")
        self.range_cbx = QComboBox(self)
        for text, code in RANGES.items():
            self.range_cbx.addItem(text, code)

        # Sampling rate selection combo box
        self.sr_cbx_label = QLabel(self)
        self.sr_cbx_label.setText("Select sampling rate for logging:")
        self.sr_cbx = QComboBox(self)
        for text, code in SAMPLING_RATES.items():
            self.sr_cbx.addItem(text, code)
        self.sr_cbx.setCurrentText('2500 sps')  # Defaults to 2500 sps

        # start, reset buttons
        self.start_button = QPushButton("Start")
        self.start_button.clicked.connect(self.start_pressed)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setEnabled(False)
        self.reset_button.clicked.connect(self.request_stop)

        # layout the three buttons in a horizontal row
        self.button_container = QWidget()
        self.button_layout = QHBoxLayout(self.button_container)
        self.button_layout.addStretch()  # Add space on the left
        self.button_layout.addWidget(self.start_button)
        self.button_layout.addWidget(self.reset_button)
        self.button_layout.addStretch()  # Add space on the right

        # initialize save file path and max measurements
        self.save_file = None
        self.max_measurements = 1000  # default to 1000 if user does not specify

        # LCD displays for Bx, By, Bz
        self.lcdx_label = QLabel(self)
        self.lcdx_label.setText("Bx (mT):")
        self.lcdx = QLCDNumber(self)
        self.lcdx.setDigitCount(6)
        self.lcdx.setSegmentStyle(QLCDNumber.Flat)
        self.lcdx.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lcdx.setMinimumSize(200, 80)
        self.lcdx.setMaximumSize(400, 160)
        self.lcdx_container = QWidget()
        self.lcdx_layout = QVBoxLayout(self.lcdx_container)
        self.lcdx_layout.addStretch()
        self.lcdx_layout.addWidget(self.lcdx_label)
        self.lcdx_layout.addWidget(self.lcdx)
        self.lcdx_layout.addStretch()

        self.lcdy_label = QLabel(self)
        self.lcdy_label.setText("By (mT):")
        self.lcdy = QLCDNumber(self)
        self.lcdy.setDigitCount(6)
        self.lcdy.setSegmentStyle(QLCDNumber.Flat)
        self.lcdy.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lcdy.setMinimumSize(200, 80)
        self.lcdy.setMaximumSize(400, 160)
        self.lcdy_container = QWidget()
        self.lcdy_layout = QVBoxLayout(self.lcdy_container)
        self.lcdy_layout.addStretch()
        self.lcdy_layout.addWidget(self.lcdy_label)
        self.lcdy_layout.addWidget(self.lcdy)
        self.lcdy_layout.addStretch()

        self.lcdz_label = QLabel(self)
        self.lcdz_label.setText("Bz (mT):")
        self.lcdz = QLCDNumber(self)
        self.lcdz.setDigitCount(6)
        self.lcdz.setSegmentStyle(QLCDNumber.Flat)
        self.lcdz.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lcdz.setMinimumSize(200, 80)
        self.lcdz.setMaximumSize(400, 160)
        self.lcdz_container = QWidget()
        self.lcdz_layout = QVBoxLayout(self.lcdz_container)
        self.lcdz_layout.addStretch()
        self.lcdz_layout.addWidget(self.lcdz_label)
        self.lcdz_layout.addWidget(self.lcdz)
        self.lcdz_layout.addStretch()

        # layout three LCDs in a horizontal row
        self.lcd_container = QWidget()
        self.lcd_layout = QHBoxLayout(self.lcd_container)
        self.lcd_layout.addStretch()  # Add space on the left
        self.lcd_layout.addWidget(self.lcdx_container)
        self.lcd_layout.addWidget(self.lcdy_container)
        self.lcd_layout.addWidget(self.lcdz_container)
        self.lcd_layout.addStretch()  # Add space on the right

        # layout of application
        self.container = QWidget()
        self.layout = QVBoxLayout(self.container)
        self.layout.addWidget(self.port_cbx_label)
        self.layout.addWidget(self.port_cbx)
        self.layout.addWidget(self.range_cbx_label)
        self.layout.addWidget(self.range_cbx)

        # save options row: checkbox + file selector
        self.save_checkbox = QCheckBox("Save results")
        self.save_checkbox.stateChanged.connect(self.toggle_save_options)
        self.file_lineedit = QLineEdit(self)
        self.file_lineedit.setPlaceholderText("Select file...")
        self.browse_button = QPushButton("Browse")
        self.browse_button.clicked.connect(self.browse_file)

        self.save_container = QWidget()
        self.save_layout = QHBoxLayout(self.save_container)
        self.save_layout.addWidget(self.save_checkbox)
        self.save_layout.addWidget(self.file_lineedit)
        self.save_layout.addWidget(self.browse_button)
        self.layout.addWidget(self.save_container)

        # maximum measurements input
        self.max_label = QLabel("Max number of measurements:")
        self.max_lineedit = QLineEdit(self)
        self.max_lineedit.setPlaceholderText("e.g. 1000")
        self.max_container = QWidget()
        self.max_layout = QHBoxLayout(self.max_container)
        self.max_layout.addWidget(self.max_label)
        self.max_layout.addWidget(self.max_lineedit)
        self.layout.addWidget(self.max_container)

        self.layout.addWidget(self.sr_cbx_label)
        self.layout.addWidget(self.sr_cbx)

        self.layout.addWidget(self.button_container)
        self.layout.addWidget(self.lcd_container)

        self.setCentralWidget(self.container)

        # initial state
        self.toggle_save_options()

        # port list update timer
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_things)
        self.timer.start(1000)  # update every second
    
    def toggle_save_options(self):
        is_checked = self.save_checkbox.isChecked()
        self.file_lineedit.setEnabled(is_checked)
        self.browse_button.setEnabled(is_checked)
        self.max_label.setEnabled(is_checked)
        self.max_lineedit.setEnabled(is_checked)
        self.sr_cbx_label.setEnabled(is_checked)
        self.sr_cbx.setEnabled(is_checked)
    
    def browse_file(self):
        # prompt user for save filename
        path, _ = QFileDialog.getSaveFileName(self, "Select file to save to", "", "CSV Files (*.csv);;All Files (*)")
        if path:
            self.file_lineedit.setText(path)
            self.save_file = path

    def update_things(self):
        if self.busy_measuring:
            return

        # update the list of available ports
        self.port_list.clear()
        self.port_str_list.clear()
        ports = serial.tools.list_ports.comports()
        for port, desc, hwid in sorted(ports):
            if desc != "n/a":
                self.port_str_list.append(f"{port}: {desc}")
                self.port_list.append(port)
        
        # update combo box with new list
        self.port_cbx.blockSignals(True)        # block selection signals when updating list
        current_text = self.port_cbx.currentText()
        self.port_cbx.clear()
        self.port_cbx.addItems(self.port_str_list)

        if current_text in self.port_str_list:  # if the selected port still exists
            index = self.port_str_list.index(current_text)
            self.port_cbx.setCurrentIndex(index)    # selection to the new index of the same port
        else:                                   # if the selected port doesn't exist
            self.port_cbx.setCurrentIndex(-1)   # don't select any port
        self.port_cbx.blockSignals(False)       # unblock selection signals

    def read_settings(self):
        # read settings from comboboxes and check if any of them are empty
        index = self.port_cbx.currentIndex()
        if index < 0:
            QMessageBox.warning(self, "No port selected", "Please select a serial device.")
            return False
        else:
            self.port_name = self.port_list[index]

        self.range = self.range_cbx.currentData()
        self.sampling_rate = self.sr_cbx.currentData()

        return True
    
    @Slot(list)
    def update_lcd(self, data_list):
        Bx, By, Bz = data_list

        self.lcdx.display(f"{Bx:.01f}")
        self.lcdy.display(f"{By:.01f}")
        self.lcdz.display(f"{Bz:.01f}")

    def start_pressed(self):
        if self.save_checkbox.isChecked():
            self.start_logging()
        else:
            self.start_monitor()

    def start_logging(self):
        if not self.read_settings():    # read settings and stop if any of them are empty
            return

        # read max measurements if provided, otherwise default to 1000
        if self.max_lineedit.text().strip():
            try:
                self.max_measurements = int(self.max_lineedit.text())
            except ValueError:
                QMessageBox.warning(self, "Input Error", "Max measurements must be an integer.")
                return
        else:
            self.max_measurements = 1000

        # disable inputs to prevent changes during logging
        self.port_cbx.setEnabled(False)
        self.sr_cbx.setEnabled(False)
        self.range_cbx.setEnabled(False)
        self.save_checkbox.setEnabled(False)
        self.file_lineedit.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.max_lineedit.setEnabled(False)
        self.start_button.setEnabled(False)
        self.reset_button.setEnabled(True)
        
        # start thread for receiving serial port data
        self.thread = QThread()
        if self.save_checkbox.isChecked():
            file_name = self.save_file
        else:
            file_name = None
        self.worker = SerialWorker(self.port_name, file_name, 115200, self.sampling_rate, self.range, self.max_measurements)
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.run)
        self.worker.clock.connect(self.update_lcd)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.measurement_finished)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.worker.error.connect(self.show_error)

        self.busy_measuring = True
        self.thread.start()

    @Slot(str)
    def show_error(self, message):
        QMessageBox.critical(self, "Error", message)

    def start_monitor(self):
        if not self.read_settings():    # read settings and stop if any of them are empty
            return

        # disable inputs to prevent changes during monitoring
        self.port_cbx.setEnabled(False)
        self.sr_cbx.setEnabled(False)
        self.range_cbx.setEnabled(False)
        self.save_checkbox.setEnabled(False)
        self.file_lineedit.setEnabled(False)
        self.browse_button.setEnabled(False)
        self.max_lineedit.setEnabled(False)
        self.start_button.setEnabled(False)
        self.reset_button.setEnabled(True)
        
        # start thread for receiving serial port data
        self.thread = QThread()
        self.worker = MonitorWorker(self.port_name, measuring_range=self.range)
        self.worker.moveToThread(self.thread)

        self.thread.started.connect(self.worker.start)
        self.worker.clock.connect(self.update_lcd)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.measurement_finished)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.worker.error.connect(self.show_error)

        self.busy_measuring = True
        self.thread.start()


    def request_stop(self):
        # ask the work to stop when the reset button is pressed
        if not self.worker:     # if the worker isn't active, do nothing
            return

        self.reset_button.setEnabled(False)     # disable the reset button after pressed

        try:
            # Request the worker to stop.
            if isinstance(self.worker, MonitorWorker):
                 QMetaObject.invokeMethod(self.worker, "stop", Qt.QueuedConnection)
            else:
                 self.worker.stop() # Direct call for SerialWorker
        except RuntimeError:
            # This handles the brief moment when the worker has just finished but measurement_finished hasn't cleaned up the states
            pass


    @Slot()
    def measurement_finished(self):
        if self.thread:
            self.thread.quit()
            self.thread.wait(2000) # Wait for thread to finish, with timeout.

        self.busy_measuring = False

        # enable inputs after reset
        self.port_cbx.setEnabled(True)
        self.range_cbx.setEnabled(True)
        self.save_checkbox.setEnabled(True)
        self.start_button.setEnabled(True)
        self.reset_button.setEnabled(False)

        # enable sampling rage combobox if the save checkbox is checked
        self.toggle_save_options()
        
        self.worker = None
        self.thread = None


class SerialWorker(QObject):
    finished = Signal()
    clock = Signal(list)
    error = Signal(str)

    latest_data = [0, 0, 0]

    # Give up when no new data arrives for this long.
    # At the slowest rate, a full batch takes about 0.2 s.
    data_timeout_s = 3

    def __init__(self, port_name, file_name, buadrate=115200, sampling_rate=0, measuring_range=0, max_measurements=1000):
        super().__init__()
        self.buffer = []
        self.csv_batch_size = 10
        self.serial_batch_size = 64
        self.frame_size = 12
        self.multiplier = RANGE_MULTIPLIERS

        self.port_name = port_name
        self.file_name = file_name
        self.buadrate = buadrate
        self.sampling_rate = sampling_rate
        self.measuring_range = measuring_range
        self.max_measurements = max_measurements
        self._stop_requested = False

        self.period_us = SAMPLE_PERIODS_US[sampling_rate]
        self.previous_time = None
        self.samples_lost = 0
        self.gap_count = 0
        self.first_gap_time = 0

        # We emit display updates from within the serial read loop.
        # A QTimer would not fire reliably while run() blocks the thread's event loop.
    
    def stop(self):
        self._stop_requested = True

    def check_for_gap(self, t1):
        # The meter loses samples when it can't send them fast enough, which leaves a gap in the timestamps.
        if self.previous_time is not None:
            step = (t1 - self.previous_time) & 0xFFFFFFFF       # the 32-bit time wraps after 71 minutes
            lost = round(step / self.period_us) - 1
            if lost > 0:
                self.gap_count += 1
                self.samples_lost += lost
                if self.gap_count == 1:     # report the first gap now, and the total at the end if there are more
                    self.first_gap_time = self.previous_time
                    message = (f"Samples were lost at {self.previous_time / 1e6:.3f} s (about {lost}). Logging continues.\n"
                               "Try a lower sampling rate, or close other programs.")
                    log.warning(message)
                    self.error.emit(message)
        self.previous_time = t1

    @Slot()
    def run(self):
        f = None
        writer = None
        failure_message = None
        n_received = 0
        try:
            with serial.Serial(self.port_name, self.buadrate, timeout=0.1) as ser:
                if self.file_name:
                    f = open(self.file_name, "w", newline="")
                    writer = csv.writer(f)
                    writer.writerow(["time", "Bx", "By", "Bz"])

                # write 7-byte setting command to STM32
                ser.reset_input_buffer()
                bytes_to_write = self.sampling_rate.to_bytes(1, "little")
                setting_command = b"H" + bytes_to_write
                bytes_to_write = self.measuring_range.to_bytes(1, "little")
                setting_command += bytes_to_write
                bytes_to_write = self.max_measurements.to_bytes(4, "little")
                setting_command += bytes_to_write
                ser.write(setting_command)
                log.debug("Setting command sent: %s", setting_command)

                # wait for confirmation from STM32
                bytes_read = b"0"
                deadline = time.monotonic() + self.data_timeout_s
                while bytes_read != b"D" and not self._stop_requested:
                    if time.monotonic() > deadline:
                        failure_message = "The meter didn't respond. Please check port selection."
                        break
                    bytes_read = ser.read(1)
                    time.sleep(0.01)
                else:
                    log.debug("Setting confirmed.")

                i_batch = 0
                expected_bytes = min(self.max_measurements, self.serial_batch_size) * self.frame_size + 1
                while not failure_message and not self._stop_requested and i_batch * self.serial_batch_size < self.max_measurements:
                    # Read a whole batch, but give up if no new bytes arrive for too long.
                    # Read the bytes as they arrive instead of waiting for in_waiting to reach a whole batch:
                    # after a stall, Linux keeps the port paused until the waiting bytes are read.
                    raw_data = b""
                    deadline = time.monotonic() + self.data_timeout_s
                    while not self._stop_requested and len(raw_data) < expected_bytes:
                        new_data = ser.read(expected_bytes - len(raw_data))     # returns after 0.1 s at the latest
                        if new_data:
                            raw_data += new_data
                            deadline = time.monotonic() + self.data_timeout_s
                        elif time.monotonic() > deadline:
                            failure_message = f"The meter stopped sending data. Received {n_received} of {self.max_measurements} samples."
                            break

                    if self._stop_requested or failure_message:
                        ser.write(b"S")
                        break

                    # +1 for block length info at 0th byte
                    block_length = raw_data[0]
                    log.debug("block_length=%d", block_length)

                    for i in range(block_length):
                        block_begin = i * self.frame_size + 1       # block begin index in buffer
                        t1 = int.from_bytes(raw_data[block_begin : block_begin + 4], "little")
                        Bx = int.from_bytes(raw_data[block_begin + 4 : block_begin + 6], "little", signed=True) * self.multiplier[self.measuring_range]
                        By = int.from_bytes(raw_data[block_begin + 6 : block_begin + 8], "little", signed=True) * self.multiplier[self.measuring_range]
                        Bz = int.from_bytes(raw_data[block_begin + 8 : block_begin + 10], "little", signed=True) * self.multiplier[self.measuring_range]
                        self.check_for_gap(t1)
                        self.buffer.append([f"{t1}", f"{Bx:.2f}", f"{By:.2f}", f"{Bz:.2f}"])
                        self.latest_data = [Bx, By, Bz]

                    i_batch += 1
                    n_received += block_length

                    # write to CSV file if enabled
                    if writer and i_batch % self.csv_batch_size == 0:
                        writer.writerows(self.buffer)
                        self.buffer.clear()
                        self.clock.emit(self.latest_data)
                    
                    left_bytes = self.max_measurements - i_batch * self.serial_batch_size
                    if left_bytes > self.serial_batch_size:
                        expected_bytes = self.serial_batch_size * self.frame_size + 1
                    else:       # if the last batch is shorter than the serial batch size
                        expected_bytes = left_bytes * self.frame_size + 1

                if writer and len(self.buffer):
                    writer.writerows(self.buffer)
                    self.buffer.clear()
                    self.clock.emit(self.latest_data)

        except Exception:
            log.exception("Logging failed")
            failure_message = "Something went wrong. Please check port selection."
            if n_received:      # it worked at first, so the meter was probably unplugged
                failure_message = (f"Lost connection to {self.port_name}. "
                                   f"Received {n_received} of {self.max_measurements} samples.")
                if writer:      # save the samples that weren't written yet
                    try:
                        writer.writerows(self.buffer)
                        self.buffer.clear()
                    except OSError:
                        log.exception("Saving the last samples failed")
                        failure_message = f"Could not write to {self.file_name}."
        finally:
            if f:
                f.close()
            if failure_message:     # report it after the received samples are saved
                log.warning(failure_message)
                self.error.emit(failure_message)
            if self.gap_count > 1:      # the first gap was reported when it was found
                message = (f"Samples were lost in {self.gap_count} places (about {self.samples_lost} in total). "
                           f"The first was at {self.first_gap_time / 1e6:.3f} s.")
                log.warning(message)
                self.error.emit(message)
            log.debug("Serial worker finished.")
            self.finished.emit()


class MonitorWorker(QObject):
    finished = Signal()
    clock = Signal(list)
    error = Signal(str)

    def __init__(self, port_name, measuring_range=0, buadrate=115200):
        super().__init__()
        self.port_name = port_name
        self.buadrate = buadrate
        self.measuring_range = measuring_range
        
        self.ser = None
        self._timer = None
        self._stopped = False
        
        self.multiplier = RANGE_MULTIPLIERS
        self.frame_size = 12
        
        # In monitor mode, we request one sample at a time, the lowest sampling rate has the least noise
        self.sampling_rate = SAMPLING_RATES["312.5 sps"]
        self.max_measurements = 1

    @Slot()
    def start(self):
        self._timer = QTimer()
        self._timer.timeout.connect(self.get_sample)
        try:
            self.ser = serial.Serial(self.port_name, self.buadrate, timeout=0.5)
            self._timer.start(250)
        except serial.SerialException as e:
            # QMessageBox.critical(None, "Port Error", f"Failed to open port {self.port_name}.\n{e}")
            log.error("Failed to open port %s: %s", self.port_name, e)
            self.error.emit(f"Failed to open port {self.port_name}.\n{e}")
            self.finished.emit()

    @Slot()
    def stop(self):
        if self._stopped:
            return
        self._stopped = True

        if self._timer:
            self._timer.stop()

        try:
            if self.ser and self.ser.is_open:
                self.ser.close()
        except Exception as e:
            log.debug("Closing the port failed", exc_info=True)
        self.finished.emit()

    @Slot()
    def get_sample(self):
        if not self.ser or not self.ser.is_open:
            return

        try:
            # write 7-byte setting command to STM32 to request one sample
            self.ser.reset_input_buffer()
            bytes_to_write = self.sampling_rate.to_bytes(1, "little")
            setting_command = b"H" + bytes_to_write
            bytes_to_write = self.measuring_range.to_bytes(1, "little")
            setting_command += bytes_to_write
            bytes_to_write = self.max_measurements.to_bytes(4, "little")
            setting_command += bytes_to_write
            self.ser.write(setting_command)
            
            # wait for confirmation from STM32
            if self.ser.read(1) != b'D':
                return

            expected_bytes = self.frame_size + 1    # expect one length byte and one frame
            
            raw_data = self.ser.read(expected_bytes)
            if len(raw_data) < expected_bytes:
                return
                
            Bx = int.from_bytes(raw_data[5:7], "little", signed=True) * self.multiplier[self.measuring_range]
            By = int.from_bytes(raw_data[7:9], "little", signed=True) * self.multiplier[self.measuring_range]
            Bz = int.from_bytes(raw_data[9:11], "little", signed=True) * self.multiplier[self.measuring_range]

            self.clock.emit([Bx, By, Bz])

        except Exception as e:
            # This can happen if the device is unplugged.
            log.error("Lost connection to %s: %s", self.port_name, e)
            self.error.emit(f"Lost connection to {self.port_name}: {e}")
            self.stop()


if __name__ == "__main__":
    # show debug messages only when started with --debug
    debug = "--debug" in sys.argv
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()

    sys.exit(app.exec())
