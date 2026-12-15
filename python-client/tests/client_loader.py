"""Finds the client code, so the tests work before and after restructuring.

Today the client is one script, gauss-meter-v2.py. After the planned
restructure it will be a package, gauss_meter, with the window in
main_window.py and the workers in workers.py. load_client() returns the
same three classes either way.

The tests replace the serial port by patching serial.Serial and
serial.tools.list_ports.comports on the serial modules themselves. That works
as long as the client calls them through the module (serial.Serial(...)),
not through "from serial import Serial".
"""
import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

# Qt must not open real windows during tests. Set this before importing PySide6.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

CLIENT_DIR = Path(__file__).resolve().parent.parent
# set GAUSS_METER_SCRIPT to test another copy of the script, such as an older version
SCRIPT = Path(os.environ.get("GAUSS_METER_SCRIPT", CLIENT_DIR / "gauss-meter-v2.py"))


def load_client():
    if str(CLIENT_DIR) not in sys.path:
        sys.path.insert(0, str(CLIENT_DIR))

    # after the restructure: import from the package
    if importlib.util.find_spec("gauss_meter") is not None:
        main_window = importlib.import_module("gauss_meter.main_window")
        workers = importlib.import_module("gauss_meter.workers")
        return SimpleNamespace(
            MainWindow=main_window.MainWindow,
            SerialWorker=workers.SerialWorker,
            MonitorWorker=workers.MonitorWorker,
        )

    # before the restructure: load the single script by its path,
    # because its name contains a hyphen and can't be imported normally
    spec = importlib.util.spec_from_file_location("gauss_meter_v2", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return SimpleNamespace(
        MainWindow=module.MainWindow,
        SerialWorker=module.SerialWorker,
        MonitorWorker=module.MonitorWorker,
    )
