"""Native physical publication drivers. Stage and verify the whole set before publishing."""
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from PySide6.QtCore import QFile, QIODevice, QMarginsF, QRectF, QSize, QSizeF
from PySide6.QtGui import QImage, QImageReader, QPageSize, QPainter, QPdfWriter
from PySide6.QtSvg import QSvgGenerator

from . import __version__
from .analysis_contracts import file_sha256
from .figure_io_csv import write_csv
from .figure_io_recipe import (SourceUnavailable, make_recipe, open_recipe, source_records,
                               validate_regeneration)
from .figure_models import UNITS_MM, validate
from .figure_render import paint

__all__ = ("export_figure", "open_recipe", "SourceUnavailable", "validate_regeneration", "output_paths")

_CREATOR = "Coastal Fusion " + __version__


def _tr(fig, es, en):
    return en if fig.language.startswith("en") else es


def output_paths(figure, directory, stem, *, only_recipe=False, include_recipe=True):
    """A basename only. When requested the last file is the configuration."""
    if (not stem or not stem.strip(" .") or stem != stem.strip() or stem.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', stem)
            or re.fullmatch(r"(?i)(?:con|nul|prn|aux|conin\$|conout\$|(?:com|lpt)[\d¹²³])",
                            stem.split(".")[0].rstrip())):
        raise ValueError(_tr(figure, "Elige un nombre de archivo válido, sin ruta.",
                             "Choose a valid file name without a path."))
    folder = Path(directory).resolve()
    formats = ("json",) if only_recipe else (*figure.formats, "json") if include_recipe else figure.formats
    if not formats:
        raise ValueError(_tr(figure, "Elige un formato de salida.", "Choose an output format."))
    if len(set(formats)) != len(formats) or not set(figure.formats) <= _DRIVERS.keys():
        raise ValueError(_tr(figure, "Formato de exportación desconocido o repetido.",
                             "Unknown or duplicate output format."))
    return tuple(folder / f"{stem}.{ext}" for ext in formats)


def _draw(device, prepared, control, *, scale=1., shift=0.):
    from .figure_preflight import collect, summary
    painter = QPainter()
    if not painter.begin(device):
        raise OSError("No se pudo iniciar el dibujo / Cannot start rendering.")
    try:
        painter.translate(0., shift)
        painter.scale(scale, scale)
        conflicts = {}
        with collect(conflicts=conflicts):
            paint(painter, prepared, control)
        if conflicts:
            raise ValueError(summary(conflicts))
    finally:
        ok = painter.end()
    if not ok:
        raise OSError("Dibujo incompleto / Incomplete rendering.")


def _png(path, prepared, control):
    fig = prepared.figure
    w, h = (round(value / 25.4 * fig.dpi) for value in (fig.width, fig.height))
    dpm = round(fig.dpi / .0254)
    if min(w, h, dpm) < 1 or max(w, h, dpm) > 2**31 - 1:
        raise ValueError(_tr(fig, "Dimensiones PNG no representables.", "PNG dimensions out of range."))
    image = QImage(w, h, QImage.Format_RGB32)
    if image.isNull():
        raise MemoryError(_tr(fig, "Memoria insuficiente para el PNG. Reduce dimensiones o resolución.",
                              "Insufficient memory for PNG. Reduce dimensions or resolution."))
    image.setDotsPerMeterX(dpm)
    image.setDotsPerMeterY(dpm)
    image.setText("Software", _CREATOR)
    _draw(image, prepared, control, scale=fig.dpi / 720.)
    control.checkpoint(stage="png")
    if not image.save(str(path), "PNG") or QImageReader(str(path)).size() != QSize(w, h):
        raise OSError(_tr(fig, "Error al guardar el PNG.", "Failed to write PNG."))
    return dict(pixels=[w, h], dpi=fig.dpi, dots_per_metre=dpm)


def _pdf_boxes(path, width, height):
    """Qt rounds its boxes to whole points. Preserve all PDF object offsets.

    Only match the known single page dictionary, never search/replace in a
    compressed stream. The replacement keeps Qt's six decimal places and
    exactly its byte count, so neither the xref table nor lengths move.
    """
    boxes = (b"/MediaBox ", b"/TrimBox ")
    replacement = f"[0 0 {width:.6f} {height:.6f}]".encode("ascii")
    positions = {}
    with path.open("r+b") as file:
        if not file.readline().startswith(b"%PDF-"):
            raise OSError("Invalid PDF.")
        inside = False
        for line in file:
            if line.startswith(b"/Type /Page\n"):
                inside = True
            if inside:
                if line.startswith(b">>"):
                    break
                for field in boxes:
                    if line.startswith(field):
                        original = line[len(field):].rstrip()
                        if (not re.fullmatch(rb"\[0 0 \d+\.0{6} \d+\.0{6}\]", original)
                                or len(original) < len(replacement)):
                            raise OSError("Unsupported PDF page geometry.")
                        positions[field] = file.tell() - len(line) + len(field), len(original)
        if set(positions) != set(boxes):
            raise OSError("Missing PDF page dimensions.")
        file.seek(-16, os.SEEK_END)
        if not file.read().rstrip().endswith(b"%%EOF"):
            raise OSError("Incomplete PDF.")
        for offset, size in positions.values():
            file.seek(offset)
            file.write(replacement.ljust(size))


def _pdf_native(path, prepared, control):
    fig = prepared.figure
    device = QFile(str(path))
    if not device.open(QIODevice.WriteOnly | QIODevice.NewOnly):
        raise OSError(device.errorString())
    try:
        writer = QPdfWriter(device)
        writer.setCreator(_CREATOR)
        writer.setTitle(fig.title)
        writer.setResolution(720)
        size = QPageSize(QSizeF(fig.width, fig.height), QPageSize.Millimeter, "Figure", QPageSize.ExactMatch)
        if not writer.setPageSize(size) or not writer.setPageMargins(QMarginsF()):
            raise ValueError(_tr(fig, "Revisa las dimensiones del PDF.", "Check PDF page dimensions."))
        # The PDF origin is at bottom left. Undo the whole-point translation
        # of QPdfWriter so that the corrected top edge is exactly y=0.
        _draw(writer, prepared, control, shift=writer.height() - fig.height * UNITS_MM)
        del writer
        if not device.flush() or device.error() != QFile.NoError:
            raise OSError(device.errorString())
    finally:
        device.close()
    _pdf_boxes(path, fig.width * UNITS_MM / 10, fig.height * UNITS_MM / 10)
    return dict(pages=1)


def _isolated_pdf(path, prepared, sender):
    """Only data already prepared by our own process crosses this private pipe."""
    from PySide6.QtGui import QGuiApplication, QFontDatabase
    from .analysis_contracts import WorkControl
    # Windows' offscreen plugin cannot discover the user's installed fonts.
    # A windowless QGuiApplication using the desktop platform can.
    if os.name != "nt":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QGuiApplication.instance() or QGuiApplication([])
    if os.name == "nt" and app.platformName() == "offscreen":
        fonts = Path(os.environ.get("WINDIR","C:/Windows")) / "Fonts"
        for font in ("segoeui", "segoeuib", "seguisb", "seguisym"):
            QFontDatabase.addApplicationFont(str(fonts / (font+".ttf")))
    try:
        sender.send((_pdf_native(path, prepared, WorkControl()), ""))
    except Exception as error:
        sender.send((None, str(error)))
    finally:
        sender.close()


def _pdf(path, prepared, control):
    # QPdfWriter's final compression holds the GIL, even on a worker thread.
    # Above this rendering workload, offload the full, lossless page. This is
    # a scheduling decision only, never decimation or an upper bound.
    import multiprocessing as mp
    import sys
    points = sum(len(s.x) for d in prepared.data for s in getattr(d, "series", ()))
    # Windows bundles dispatch spawn via freeze_support() before starting Qt.
    unsupported_bundle = getattr(sys, "frozen", False) and sys.platform != "win32"
    # A custom font registered only in a headless parent is process-local.
    custom_headless = (os.name == "nt" and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
                       and prepared.figure.style.font != "Segoe UI")
    if points < 40000 or unsupported_bundle or custom_headless or mp.current_process().daemon:
        return _pdf_native(path, prepared, control)
    ctx = mp.get_context("spawn")
    reader, writer = ctx.Pipe(False)
    child = ctx.Process(target=_isolated_pdf, args=(path, prepared, writer))
    with reader, writer:
        child.start()
        try:
            writer.close()
            while not reader.poll(.04):
                control.checkpoint(stage="pdf")
                if not child.is_alive():
                    break
            try:
                result, reason = reader.recv()
            except EOFError as error:
                raise OSError(_tr(prepared.figure, "El proceso PDF terminó sin devolver el documento.",
                                  "The PDF process ended without returning the document.")) from error
            if result is None:
                raise OSError(reason)
            while child.is_alive():
                control.checkpoint(stage="pdf")
                child.join(.04)
            if child.exitcode != 0:
                raise OSError(_tr(prepared.figure, "Error al cerrar el proceso PDF.",
                                  "The PDF process did not exit cleanly."))
            return result
        finally:
            child.join(.2)
            if child.is_alive():
                child.terminate()
                child.join()
            child.close()


def _svg(path, prepared, control):
    fig = prepared.figure
    w, h = fig.width * UNITS_MM, fig.height * UNITS_MM
    device = QFile(str(path))
    if not device.open(QIODevice.WriteOnly | QIODevice.NewOnly):
        raise OSError(device.errorString())
    try:
        generator = QSvgGenerator(QSvgGenerator.SvgVersion.Svg11)
        generator.setOutputDevice(device)
        generator.setResolution(720)
        generator.setTitle(fig.title)
        generator.setDescription(_CREATOR)
        generator.setSize(QSize(round(w), round(h)))
        generator.setViewBox(QRectF(0, 0, w, h))
        _draw(generator, prepared, control)
        del generator
        if not device.flush() or device.error() != QFile.NoError:
            raise OSError(device.errorString())
    finally:
        device.close()
    # Generator size is restricted to integers. Restore mm and viewBox from
    # the physical model without serialising (or rasterising) the vector body.
    corrected = path.with_suffix(".xml")
    with path.open("rb") as stream, corrected.open("xb") as target:
        header = b""
        while b"<svg " not in header or b">" not in header.split(b"<svg ")[1]:
            line = stream.readline()
            if not line:
                raise OSError("Missing SVG viewport.")
            header += line
        for attribute, value in (("width", f"{fig.width}mm"), ("height", f"{fig.height}mm"),
                                 ("viewBox", f"0 0 {w} {h}")):
            header, count = re.subn(rb'\b' + attribute.encode() + rb'="[^"]+"',
                                    f'{attribute}="{value}"'.encode(), header, count=1)
            if count != 1:
                raise OSError("Missing SVG dimension.")
        target.write(header)
        while chunk := stream.read(1024 * 1024):
            control.checkpoint(stage="svg")
            target.write(chunk)
    corrected.replace(path)
    for i, (_, element) in enumerate(ET.iterparse(path, events=("end",))):
        if i % 1024 == 0:
            control.checkpoint(i, stage="svg")
        element.clear()
    return dict(view_box=[0, 0, w, h])


def _csv(path, prepared, control):
    return dict(rows=write_csv(path, prepared, control))


_DRIVERS = {"pdf": _pdf, "svg": _svg, "png": _png, "csv": _csv}


def _publish(staged, targets):
    """No-clobber commit. Cancellation ceases once the first file is claimed."""
    claimed = []
    try:
        for path, target in zip(staged, targets, strict=True):
            info = path.stat()
            if os.name == "nt":
                # Windows rename fails atomically on existing destinations.
                os.rename(path, target)
            else:
                # POSIX rename would replace an existing file.
                os.link(path, target)
            claimed.append((target, info))
    except BaseException:
        for target, info in reversed(claimed):
            if target.exists() and os.path.samestat(info, target.stat(follow_symlinks=False)):
                target.unlink()
        raise


def export_figure(prepared, sources, directory, stem, control, *, only_recipe=False, include_recipe=True):
    """Worker operation. Recipe-only leaves all preferred formats in the model."""
    figure = prepared.figure
    validate(figure)
    control.checkpoint(stage="export")
    targets = output_paths(figure, directory, stem, only_recipe=only_recipe, include_recipe=include_recipe)
    folder = targets[-1].parent
    folder.mkdir(exist_ok=True, parents=True)
    for target in targets:
        if os.path.lexists(target):
            raise FileExistsError(_tr(figure, "Ya existe. Cambia el nombre", "Already exists. Rename") +
                                  f" ({target.name})")
    sources = tuple(sources)
    records = source_records(figure, sources, folder, control)
    with TemporaryDirectory(prefix=".cf-figure-", dir=folder) as temp:
        staged = [Path(temp) / p.name for p in targets]
        files = {}
        for i, ext in enumerate(() if only_recipe else figure.formats):
            control.checkpoint(i, len(staged), ext)
            path = staged[i]
            metadata = _DRIVERS[ext](path, prepared, control)
            files[ext] = dict(name=path.name, bytes=path.stat().st_size, sha256=file_sha256(path, control), **metadata)
        if include_recipe or only_recipe:
            control.checkpoint(len(files), len(staged), "recipe")
            document = make_recipe(prepared, records, files, control)
            with staged[-1].open("x", encoding="utf-8", newline="\n") as out:
                json.dump(document, out, indent=2, allow_nan=False, ensure_ascii=False)
                out.write("\n")
        for path in staged:
            if not path.stat().st_size:
                raise OSError(f"Empty export ({path.name})")
            with path.open("rb+") as f:
                os.fsync(f.fileno())
        for src in sources:
            if any(r["fingerprint"] == src.info.fingerprint for r in records):
                src.check_revision()
        control.checkpoint(len(staged), len(staged), "publish")
        _publish(staged, targets)
    return targets
