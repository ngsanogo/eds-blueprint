"""Writes a list as a spreadsheet, whose cells are all text.

A spreadsheet opens a list separated by commas as it likes: the number of a
patient that begins with zeros loses them, and is another patient's. In this
format (ECMA-376) a cell says what it holds.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from xml.sax.saxutils import escape

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_DOCUMENT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_KIND = "application/vnd.openxmlformats-officedocument.spreadsheetml"

_AROUND = {
    "[Content_Types].xml": (
        f'<Types xmlns="{_PACKAGE}/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{_KIND}.sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_KIND}.worksheet+xml"/>'
        "</Types>"
    ),
    "_rels/.rels": (
        f'<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{_DOCUMENT}/officeDocument" Target="xl/workbook.xml"/>'
        "</Relationships>"
    ),
    "xl/_rels/workbook.xml.rels": (
        f'<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{_DOCUMENT}/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    ),
}


# How wide a column may be, in characters: a long name does not push the others off the screen.
_WIDEST = 48


def _columns(rows: Sequence[Sequence[str]]) -> str:
    """As wide as what they hold: a spreadsheet shows eight characters unless it is told."""
    widths = (min(max(map(len, column)) + 2, _WIDEST) for column in zip(*rows, strict=True))
    return "".join(
        f'<col min="{n}" max="{n}" width="{width}" customWidth="1"/>'
        for n, width in enumerate(widths, start=1)
    )


def _row(values: Sequence[str]) -> str:
    cells = (
        f'<c t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>'
        for value in values
    )
    return f"<row>{''.join(cells)}</row>"


def workbook(title: str, labels: Sequence[str], rows: Sequence[Sequence[str]]) -> bytes:
    """A spreadsheet of one sheet, whose first row is `labels`."""
    held = io.BytesIO()
    name = escape(title, {'"': "&quot;"})
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as package:
        for path, text in _AROUND.items():
            package.writestr(path, _HEAD + text)
        package.writestr(
            "xl/workbook.xml",
            f'{_HEAD}<workbook xmlns="{_SHEET}" xmlns:r="{_DOCUMENT}">'
            f'<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        with package.open("xl/worksheets/sheet1.xml", "w") as sheet:
            columns = _columns([labels, *rows])
            sheet.write(
                f'{_HEAD}<worksheet xmlns="{_SHEET}"><cols>{columns}</cols><sheetData>'.encode()
            )
            sheet.write(_row(labels).encode())
            for values in rows:
                sheet.write(_row(values).encode())
            sheet.write(b"</sheetData></worksheet>")
    return held.getvalue()
