"""Diagnostics of the frame: ``epiframe doctor``, the WebUI Diagnostics page and
``/api/get_diagnostics``.

Every check looks at one thing (the display interface, ImageMagick, the photo
sources, the network, the power supply, the watchdogs, ...) and says what it
found and, for a problem, how to fix it. The checks only read: nothing is
changed, started or created. A check that doesn't apply (SPI with an HDMI
display, Google Drive when it isn't used, a computer that is not a Raspberry
Pi) is skipped.
"""
