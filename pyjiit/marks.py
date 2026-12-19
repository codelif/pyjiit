"""Read event-wise marks PDFs downloaded from the JIIT portal."""

import re
import zlib
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterator, Optional, TypedDict


class Score(TypedDict, total=False):
    """A value (obtained and max), absent, na, or other (raw text)."""

    type: str
    obtained: float
    max: float
    raw: str


@dataclass
class EventScore:
    """Marks and weightage for one exam event."""

    event: str
    marks: Optional[Score]
    weighted: Optional[Score]


@dataclass
class SubjectMarks:
    """Scores in the same order as the report's events."""

    code: str
    name: str
    scores: list[EventScore]


@dataclass
class MarksReport:
    """Student details, exam events, subject marks and the printed timestamp."""

    student: dict[str, str]
    events: list[str]
    subjects: list[SubjectMarks]
    generated: str


def _score(text: str) -> Optional[Score]:
    if not text:
        return None
    if text == "-":
        return {"type": "na"}
    if text == "A":
        return {"type": "absent"}
    match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", text)
    if match:
        return {"type": "value", "obtained": float(match[1]), "max": float(match[2])}
    return {"type": "other", "raw": text}


def _stream(obj: bytes, limit: int) -> bytes:
    header, _, data = obj.partition(b"stream")
    data, end, _ = data.rpartition(b"endstream")
    if not end:
        raise ValueError("Missing PDF content stream")
    if b"/FlateDecode" in header:
        decoder = zlib.decompressobj()
        try:
            data = decoder.decompress(data.lstrip(b"\r\n"), limit + 1)
        except zlib.error as exc:
            raise ValueError("Invalid compressed PDF content") from exc
        if not decoder.eof:
            raise ValueError("Incomplete or oversized PDF content")
    elif b"/Filter" in header:
        raise ValueError("Unsupported PDF compression")
    if len(data) > limit:
        raise ValueError("Oversized PDF content")
    return data


def _pages(pdf: bytes) -> Iterator[str]:
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("Expected a marks PDF")

    objects = dict(re.findall(rb"(?m)^[ \t]*(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", pdf, re.S))
    remaining = 4 * 1024 * 1024
    for page in objects.values():
        if not re.search(rb"/Type\s*/Page\b", page.partition(b"stream")[0]):
            continue
        contents = re.search(rb"/Contents\s*(\[[^]]*\]|\d+\s+\d+\s+R)", page)
        if not contents:
            continue
        streams = []
        for ref in re.findall(rb"(\d+)\s+\d+\s+R", contents[1]):
            data = _stream(objects.get(ref, b""), remaining)
            remaining -= len(data)
            streams.append(data)
        yield b"\n".join(streams).decode("cp1252", errors="replace")


def _unescape(match):
    char = match[1]
    if char[0] in "01234567":
        return bytes([int(char, 8) % 256]).decode("cp1252", errors="replace")
    return {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}.get(char, char)


def _table(page: str):
    rows = defaultdict(list)
    text = []
    args = []
    x = y = 0
    for match in re.finditer(r"%[^\r\n]*|\((?:\\.|[^()\\])*\)|[^\s()%]+", page):
        token = match[0]
        if token.startswith("%"):
            continue
        if token.startswith(("(", "/")) or re.fullmatch(r"[-+.\d]+", token):
            args.append(token)
            continue
        if token == "re" and len(args) == 4:
            left, bottom, width, height = map(float, args)
            rows[bottom].append((left, left + width, bottom + height))
        elif token == "Tm" and len(args) == 6:
            x, y = map(float, args[-2:])
        elif token == "Td" and len(args) == 2:
            x += float(args[0])
            y += float(args[1])
        elif token == "Tj" and args and args[-1].startswith("("):
            value = re.sub(r"\\([0-7]{1,3}|.)", _unescape, args[-1][1:-1]).strip()
            if value:
                text.append((x, y, value))
        args.clear()

    # a wrapped label can span several baselines inside one cell
    bottoms = sorted(rows)
    lines = defaultdict(list)
    for x, y, value in sorted(text, key=lambda item: (-item[1], item[0])):
        index = bisect_right(bottoms, y)
        if index:
            lines[bottoms[index - 1]].append((x, y, value))

    table = []
    for bottom in reversed(bottoms):
        row = []
        for left, right, top in sorted(rows[bottom]):
            parts = [t for x, y, t in lines[bottom] if left <= x < right and y < top]
            row.append("\n".join(parts).replace("-\n", "-").replace("\n", " "))
        table.append(row)
    return table, [t for _, _, t in text]


_FIELDS = {
    "Name": "name",
    "Enrollment No": "enrollmentNo",
    "Program": "program",
    "Branch": "branch",
    "Semester": "semester",
    "Registration Code": "registrationCode",
}


def _subject(row: list[str], events: list[str]) -> SubjectMarks:
    subject = re.fullmatch(r"(.+)\(([^()]+)\)", row[0])
    if not subject:
        raise ValueError("Missing subject name or code in marks PDF")
    if len(row) != 1 + 2 * len(events):
        raise ValueError("Invalid subject row in marks PDF")
    scores = [
        EventScore(event, _score(marks), _score(weighted))
        for event, marks, weighted in zip(events, row[1::2], row[2::2])
    ]
    return SubjectMarks(subject[2], subject[1].rstrip(), scores)


def parse_marks(pdf_bytes: bytes) -> MarksReport:
    """Read the bytes returned by Webportal.download_marks.

    :returns: A report with empty events and subjects if the portal found no data.
    :raises ValueError: If the PDF is invalid or the marks table cannot be read.
    """
    report = MarksReport({}, [], [], "")
    empty = False
    for page in _pages(pdf_bytes):
        rows, text = _table(page)
        for line in text:
            if re.search(r"\d\d:\d\d:\d\d IST \d{4}$", line):
                report.generated = line
            if line.startswith("No Data Found") and "Subject Marks(Event Wise)" in text:
                empty = True
            label, _, value = line.partition(":")
            if label in _FIELDS and value.strip():
                report.student[_FIELDS[label]] = value.strip()

        in_table = bool(report.events) and not any(row[0] == "Subject Code" for row in rows)
        for row in rows:
            if row[0] == "Subject Code":
                events = row[1:]
                if not events or not all(events) or (report.events and events != report.events):
                    raise ValueError("Invalid exam event headers")
                report.events = events
                in_table = True
            elif row[0] == "Legend":
                break
            elif in_table and row[1:3] != ["OM/FM", "OW/WT"]:
                report.subjects.append(_subject(row, report.events))

    if not report.subjects and not empty:
        raise ValueError("No marks table found in PDF")
    return report
