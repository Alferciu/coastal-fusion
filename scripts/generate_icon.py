"""Render the project's original SVG into a multiresolution Windows icon."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6 import QtCore, QtGui, QtSvg


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    source = root / "assets" / "app.svg"
    destination = root / "assets" / "app.ico"
    renderer = QtSvg.QSvgRenderer(str(source))
    if not renderer.isValid():
        raise ValueError("The original application SVG is invalid.")
    image = QtGui.QImage(256, 256, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    data = QtCore.QByteArray()
    buffer = QtCore.QBuffer(data)
    if not buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise OSError("The application icon could not be rendered.")
    buffer.close()
    Image.open(BytesIO(bytes(data))).save(destination, format="ICO",
        sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
    print(f"Generated {destination}")


if __name__ == "__main__":
    main()
