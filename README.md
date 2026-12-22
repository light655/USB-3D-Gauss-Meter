# USB 3D-Gauss Meter

![](./document/gauss-meter-system-diagram.webp)
This project is a USB 3D-Gauss Meter based on Texas Instruments' TMAG5170 Hall Sensor.
The Gauss Meter is powered by an STM32, which sends the measured data through USB to a host computer.
A Python GUI client shows the measurement results on the computer screen, or log it in a CSV file.
The maximum sample rate is 10000 samples per second. Rates above 2500 samples per second need firmware v2.1.0 or later.

## Files
- document: Images used in this README file.
- firmware: Source code of the firmware for the STM32.
- hardware: KiCad project of the PCB design.
- python-client: The Python GUI client. Please visit [my website](https://light655.github.io/Product/gauss_meter.html) for instructions.
- shell: The 3D-printed shell model.

## Python GUI client
Please visit [my website](https://light655.github.io/Product/gauss_meter.html) for instructions.
