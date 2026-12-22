"""Read event-wise marks PDFs downloaded from the JIIT portal."""

import re
import zlib
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterator, Optional, TypedDict

_MAX_CONTENT_BYTES = 4 * 1024 * 1024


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


def _page_order(objects: dict[bytes, bytes]) -> Iterator[bytes]:
    root = next((obj for obj in objects.values() if b"/Catalog" in obj.partition(b"stream")[0]), b"")
    pages = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", root)
    if not pages:
        yield from objects.values()
        return

    pending = [pages[1]]
    seen = set()
    while pending:
        ref = pending.pop()
        if ref in seen or ref not in objects:
            raise ValueError("Invalid PDF page tree")
        seen.add(ref)
        page = objects[ref]
        kids = re.search(rb"/Kids\s*\[([^]]*)\]", page)
        if kids:
            pending.extend(reversed(re.findall(rb"(\d+)\s+\d+\s+R", kids[1])))
        else:
            yield page


def _pages(pdf: bytes) -> Iterator[str]:
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("Expected a marks PDF")

    objects = dict(re.findall(rb"(?m)^[ \t]*(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", pdf, re.S))
    remaining = _MAX_CONTENT_BYTES
    for page in _page_order(objects):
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


def _pdf_text(token: str) -> str:
    if token.startswith("<"):
        digits = "".join(token[1:-1].split())
        if len(digits) % 2:
            digits += "0"
        return bytes.fromhex(digits).decode("cp1252", errors="replace")
    return re.sub(r"\\([0-7]{1,3}|.)", _unescape, token[1:-1])


def _table(page: str):
    rows = defaultdict(set)
    text = []
    args = []
    x = y = 0
    tokens = r"%[^\r\n]*|\((?:\\.|[^()\\])*\)|<[0-9a-fA-F\s]*>|[^\s()%<>\[\]]+"
    for match in re.finditer(tokens, page):
        token = match[0]
        if token.startswith("%"):
            continue
        if token.startswith(("(", "<", "/")) or re.fullmatch(r"[-+.\d]+", token):
            args.append(token)
            continue
        if token == "re" and len(args) == 4:
            left, bottom, width, height = map(float, args)
            rows[bottom].add((left, left + width, bottom + height))
        elif token == "Tm" and len(args) == 6:
            x, y = map(float, args[-2:])
        elif token == "Td" and len(args) == 2:
            x += float(args[0])
            y += float(args[1])
        elif token in ("Tj", "TJ"):
            value = "".join(_pdf_text(a) for a in args if a.startswith(("(", "<")))
            if text and text[-1][:2] == (x, y):
                value = text.pop()[2] + value
            if value:
                text.append((x, y, value))
        args.clear()

    text = [(x, y, t.strip()) for x, y, t in text if t.strip()]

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
        cells = sorted(rows[bottom])
        for left, right, top in cells:
            parts = [t for x, y, t in lines[bottom] if left <= x < right and y < top]
            row.append("\n".join(parts).replace("-\n", "-").replace("\n", " "))
        table.append((row, cells[-1][1]))
    return table, [t for _, _, t in text]


_FIELDS = {
    "Name": "name",
    "Enrollment No": "enrollmentNo",
    "Program": "program",
    "Branch": "branch",
    "Semester": "semester",
    "Registration Code": "registrationCode",
}


def _subject(row: list[str], events: list[str], labels: list[str]) -> SubjectMarks:
    subject = re.fullmatch(r"(.+)\(([^()]+)\)", row[0])
    if not subject:
        raise ValueError("Missing subject name or code in marks PDF")
    values = row[1:]
    if not labels and len(values) == len(events):
        scores = [EventScore(event, _score(value), None) for event, value in zip(events, values)]
    elif len(values) == 2 * len(events):
        scores = []
        for i, (marks, weighted) in enumerate(zip(values[::2], values[1::2])):
            if labels and labels[2 * i] == "OW/WT":
                marks, weighted = weighted, marks
            scores.append(EventScore(events[i], _score(marks), _score(weighted)))
    else:
        raise ValueError("Invalid subject row in marks PDF")
    return SubjectMarks(subject[2], subject[1].rstrip(), scores)


def parse_marks(pdf_bytes: bytes) -> MarksReport:
    """Read the bytes returned by Webportal.download_marks.

    :returns: A report with empty events and subjects if the portal found no data.
    :raises ValueError: If the PDF is invalid or the marks table cannot be read.
    """
    report = MarksReport({}, [], [], "")
    table_right = None
    labels = []
    empty = False
    for page in _pages(pdf_bytes):
        rows, text = _table(page)
        page_text = "\n".join(text)
        if "Subject Marks(Event Wise)" in page_text and "No Data Found" in page_text:
            empty = True
        for line in text:
            if re.search(r"\d\d:\d\d:\d\d IST \d{4}$", line):
                report.generated = line
            label, _, value = line.partition(":")
            if label in _FIELDS and value.strip():
                report.student[_FIELDS[label]] = value.strip()

        if any(row[0] == "Subject Code" for row, _ in rows):
            table_right = None
        for row, right in rows:
            if row[0] == "Subject Code":
                events = row[1:]
                if not events or not all(events) or (report.events and events != report.events):
                    raise ValueError("Invalid exam event headers")
                report.events = events
                table_right = right
                labels = []
            elif table_right is None:
                continue
            elif row[0] == "Legend":
                break
            elif not row[0]:
                labels = row[1:]
                if len(labels) != 2 * len(report.events) or any(
                    {a, b} != {"OM/FM", "OW/WT"} for a, b in zip(labels[::2], labels[1::2])
                ):
                    raise ValueError("Invalid marks and weightage headers")
            else:
                if abs(right - table_right) > 0.5:
                    raise ValueError("Incomplete row in marks PDF")
                report.subjects.append(_subject(row, report.events, labels))

    if not report.subjects and not empty:
        raise ValueError("No marks table found in PDF")
    return report
