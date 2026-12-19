import json
import os
import unittest
import zlib
from dataclasses import asdict
from pathlib import Path

from pyjiit.marks import parse_marks


def pdf(content):
    data = zlib.compress(content.encode("cp1252"))
    return (
        b"%PDF-1.4\n1 0 obj\n<</Type/Page/Contents 2 0 R>>\nendobj\n"
        + f"2 0 obj\n<</Filter/FlateDecode/Length {len(data)}>>stream\n".encode()
        + data
        + b"\nendstream\nendobj\n%%EOF"
    )


TABLE = r"""
0 60 100 30 re 100 60 100 30 re
0 0 100 60 re 100 0 50 60 re 150 0 50 60 re
BT
1 0 0 1 10 110 Tm (Enrollment No: 00123)Tj
1 0 0 1 10 70 Tm (Subject Code)Tj
1 0 0 1 110 80 Tm (MID TERM)Tj
1 0 0 1 110 65 Tm (20 MARKS)Tj
1 0 0 1 10 50 Tm (Programming)Tj
1 0 0 1 10 40 Tm (Lab-)Tj
1 0 0 1 10 30 Tm (1)Tj
1 0 0 1 10 20 Tm (\(CS101\))Tj
1 0 0 1 110 20 Tm (A)Tj
1 0 0 1 155 20 Tm (0/ 20)Tj
ET
"""


class MarksTest(unittest.TestCase):
    def test_wrapped_cells_and_absence(self):
        report = parse_marks(pdf(TABLE))
        self.assertEqual(report.student["enrollmentNo"], "00123")
        self.assertEqual(report.events, ["MID TERM 20 MARKS"])
        subject, = report.subjects
        self.assertEqual((subject.code, subject.name), ("CS101", "Programming Lab-1"))
        score, = subject.scores
        self.assertEqual(score.event, report.events[0])
        self.assertEqual(score.marks, {"type": "absent"})
        self.assertEqual(score.weighted, {"type": "value", "obtained": 0.0, "max": 20.0})

    def test_score_formats(self):
        for text, expected in [
            ("15.5/ 20", {"type": "value", "obtained": 15.5, "max": 20.0}),
            ("-", {"type": "na"}),
            (" ", None),
            ("W", {"type": "other", "raw": "W"}),
        ]:
            with self.subTest(text=text):
                report = parse_marks(pdf(TABLE.replace("(A)", f"({text})")))
                self.assertEqual(report.subjects[0].scores[0].marks, expected)

    def test_no_data(self):
        report = parse_marks(pdf(r"BT (Subject Marks\(Event Wise\))Tj (No Data Found !!)Tj ET"))
        self.assertEqual(report.events, [])
        self.assertEqual(report.subjects, [])

    def test_repeated_header_on_next_page(self):
        second = TABLE.replace("CS101", "CS102").encode()
        data = pdf(TABLE).replace(
            b"%%EOF",
            b"3 0 obj\n<</Type/Page/Contents 4 0 R>>\nendobj\n"
            b"4 0 obj\n<<>>stream\n" + second + b"\nendstream\nendobj\n%%EOF",
        )
        report = parse_marks(data)
        self.assertEqual(report.events, ["MID TERM 20 MARKS"])
        self.assertEqual([s.code for s in report.subjects], ["CS101", "CS102"])

    def test_invalid_input(self):
        cases = {
            "not a PDF": b"not a PDF",
            "unrelated": pdf("BT (Other report)Tj ET"),
            "truncated": pdf(TABLE)[:-40],
            "corrupt": pdf(TABLE).replace(b"stream\n", b"stream\n!", 1),
            "missing cell": pdf(TABLE.replace("150 0 50 60 re", "")),
        }
        for case, data in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                parse_marks(data)

    @unittest.skipUnless(os.getenv("KTJIIT_MARKS_DIR"), "requires ktjiit's marks fixtures")
    def test_ktjiit_reports(self):
        files = sorted(Path(os.environ["KTJIIT_MARKS_DIR"]).glob("*.pdf"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(pdf=path.name):
                expected = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
                self.assertEqual(asdict(parse_marks(path.read_bytes())), expected)
