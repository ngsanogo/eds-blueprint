"""The list a spreadsheet opens: what it says is what is read."""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree as ET

from eds.reidentification.workbook import workbook

SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read(held: bytes) -> tuple[str, list[list[str]]]:
    """The name of the sheet and its rows, as a program that follows the links reads them."""
    with zipfile.ZipFile(io.BytesIO(held)) as package:
        assert package.testzip() is None
        parts = {name: ET.fromstring(package.read(name)) for name in package.namelist()}  # noqa: S314 - written by the test's own program
    (first,) = parts["_rels/.rels"]
    book = parts[first.attrib["Target"]]
    (link,) = parts["xl/_rels/workbook.xml.rels"]
    sheet = parts[f"xl/{link.attrib['Target']}"]
    (named,) = book.iter(f"{SHEET}sheet")
    declared = {one.attrib.get("PartName") for one in parts["[Content_Types].xml"]}
    assert {f"/{first.attrib['Target']}", f"/xl/{link.attrib['Target']}"} <= declared
    rows = []
    for row in sheet.iter(f"{SHEET}row"):
        cells = row.findall(f"{SHEET}c")
        assert {cell.attrib["t"] for cell in cells} == {"inlineStr"}
        rows.append(["".join(cell.itertext()) for cell in cells])
    return named.attrib["name"], rows


def test_each_column_is_as_wide_as_what_it_holds() -> None:
    labels = ["Nom", "Date de naissance"]
    with zipfile.ZipFile(io.BytesIO(workbook("1", labels, [["A" * 12, ""], ["A" * 99, ""]]))) as it:
        sheet = ET.fromstring(it.read("xl/worksheets/sheet1.xml"))  # noqa: S314 - written by the test's own program
    columns, data = sheet
    # A spreadsheet refuses columns that come after the rows.
    assert (columns.tag, data.tag) == (f"{SHEET}cols", f"{SHEET}sheetData")
    assert [(one.attrib["min"], one.attrib["max"], one.attrib["width"]) for one in columns] == [
        ("1", "1", "48"),
        ("2", "2", str(len(labels[1]) + 2)),
    ]
    assert read(workbook("1", labels, [])) == ("1", [labels])


def test_a_number_keeps_its_zeros_and_a_name_its_signs() -> None:
    rows = [
        ["0012", "Dupré <b> & fils", " Léa"],
        ["=1+1", "", "O\N{RIGHT SINGLE QUOTATION MARK}Neil"],
    ]
    held = workbook('Demande "1" & 2', ["Numéro", "Nom", "Prénoms"], rows)
    assert read(held) == ('Demande "1" & 2', [["Numéro", "Nom", "Prénoms"], *rows])
