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


LABELS = """
0 60 100 15 re 100 60 50 15 re 150 60 50 15 re
BT
1 0 0 1 110 65 Tm (OM/FM)Tj
1 0 0 1 155 65 Tm (OW/WT)Tj
ET
"""

TABLE = LABELS + r"""
0 75 100 25 re 100 75 100 25 re
0 0 100 60 re 100 0 50 60 re 150 0 50 60 re
BT
1 0 0 1 10 110 Tm (Enrollment No: 00123)Tj
1 0 0 1 10 80 Tm (Subject Code)Tj
1 0 0 1 110 90 Tm (MID TERM)Tj
1 0 0 1 110 80 Tm (20 MARKS)Tj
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

    def test_column_order_per_event(self):
        second = """
        200 75 100 25 re 200 60 50 15 re 250 60 50 15 re
        200 0 50 60 re 250 0 50 60 re
        BT
        1 0 0 1 210 80 Tm (FINAL)Tj
        1 0 0 1 210 65 Tm (OW/WT)Tj
        1 0 0 1 260 65 Tm (OM/FM)Tj
        1 0 0 1 210 20 Tm (9/10)Tj
        1 0 0 1 260 20 Tm (18/20)Tj
        ET
        """
        first, last = parse_marks(pdf(TABLE + second)).subjects[0].scores
        self.assertEqual(first.marks, {"type": "absent"})
        self.assertEqual(last.event, "FINAL")
        self.assertEqual(last.marks["obtained"], 18)
        self.assertEqual(last.weighted["obtained"], 9)

    def test_marks_only(self):
        table = TABLE.removeprefix(LABELS)
        table = table.replace("100 0 50 60 re 150 0 50 60 re", "100 0 100 60 re")
        table = table.replace("1 0 0 1 155 20 Tm (0/ 20)Tj", "")
        score, = parse_marks(pdf(table)).subjects[0].scores
        self.assertEqual(score.marks, {"type": "absent"})
        self.assertIsNone(score.weighted)

    def test_equivalent_pdf_encodings(self):
        expected = parse_marks(pdf(TABLE))
        for old, new in [
            ("(A)Tj", "<41>Tj"),
            ("(0/ 20)Tj", "[(0/) 10 ( 20)]TJ"),
            ("(0/ 20)Tj", "(0/ 2)Tj(0)Tj"),
            ("(Enrollment No: 00123)Tj", "(Enrollment No: 00)Tj(123)Tj"),
            ("100 0 50 60 re", "100 0 50 60 re 100 0 50 60 re"),
        ]:
            with self.subTest(new=new):
                self.assertEqual(parse_marks(pdf(TABLE.replace(old, new))), expected)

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
        tree = (
            b"5 0 obj\n<</Type/Catalog/Pages 6 0 R>>\nendobj\n"
            b"6 0 obj\n<</Type/Pages/Kids[3 0 R 1 0 R]/Count 2>>\nendobj\n"
        )
        data = data.replace(b"%%EOF", tree + b"%%EOF")
        report = parse_marks(data)
        self.assertEqual(report.events, ["MID TERM 20 MARKS"])
        self.assertEqual([s.code for s in report.subjects], ["CS102", "CS101"])
        with self.assertRaises(ValueError):
            parse_marks(data.replace(b"Kids[3", b"Kids[6"))

    def test_invalid_input(self):
        cases = {
            "not a PDF": b"not a PDF",
            "unrelated": pdf("BT (Other report)Tj ET"),
            "truncated": pdf(TABLE)[:-40],
            "corrupt": pdf(TABLE).replace(b"stream\n", b"stream\n!", 1),
            "missing cell": pdf(TABLE.replace("150 0 50 60 re", "")),
            "duplicate label": pdf(TABLE.replace("OW/WT", "OM/FM")),
        }
        for case, data in cases.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                parse_marks(data)

    @unittest.skipUnless(os.getenv("KTJIIT_MARKS_DIR"), "requires ktjiit's marks fixtures")
    def test_ktjiit_reports(self):
        folder = Path(os.environ["KTJIIT_MARKS_DIR"])
        files = sorted(folder.glob("*.pdf"))
        self.assertGreaterEqual(len(files), 14, "Incomplete ktjiit marks samples")
        self.assertEqual({p.stem for p in files}, {p.stem for p in folder.glob("*.json")})
        for path in files:
            with self.subTest(pdf=path.name):
                expected = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
                self.assertEqual(asdict(parse_marks(path.read_bytes())), expected)
