#!/usr/bin/env python3
"""Parse SLIIT marks-sheet and CA summary PDFs into dashboard data.

Adapts automatically to the specific subject/module (e.g., IT2011, SE2020, CS3040),
assessment type (Midterm, Final, CA Summary, etc.), and weightage from report headers.

Usage:
    python parse_pdf.py path/to/results.pdf
    python parse_pdf.py path/to/results.pdf --anonymize
    python parse_pdf.py path/to/results.pdf --subject-code IT2011 --subject-title "AI & ML"
"""
import argparse
import json
import re
import sys
from pathlib import Path

import pdfplumber

# Multi-format row patterns:
# Format B (No student name: No, Reg, Mark, Grade, Status): e.g. "1 IT 23 1724 32 66.6 C Pass"
ROW_B = re.compile(
    r"^(?P<idx>[\d,]+)\s+(?P<reg>[A-Z]{2,4}\s+\d{2}\s+\d{4}\s+\d{2})\s+"
    r"(?P<mark>\d+(?:\.\d+)?|-)\s+(?P<grade>[A-Z][+-]?|[A-Z]{1,2})(?:\s+(?P<status>Pass|Fail))?\s*$",
    re.I,
)

# Format B absent without mark: "13 IT 24 1019 48 E Fail"
ROW_B_NOMARK = re.compile(
    r"^(?P<idx>[\d,]+)\s+(?P<reg>[A-Z]{2,4}\s+\d{2}\s+\d{4}\s+\d{2})\s+"
    r"(?P<grade>[A-Z][+-]?|[A-Z]{1,2})\s+(?P<status>Pass|Fail)\s*$",
    re.I,
)

# Format C (With name, mark, grade, status): e.g. "1 IT 23 1724 32 Silva A. 66.6 C Pass"
ROW_C = re.compile(
    r"^(?P<idx>[\d,]+)\s+(?P<reg>[A-Z]{2,4}\s+\d{2}\s+\d{4}\s+\d{2})\s+(?P<name>.+?)\s+"
    r"(?P<mark>\d+(?:\.\d+)?|-)\s+(?P<grade>[A-Z][+-]?|[A-Z]{1,2})(?:\s+(?P<status>Pass|Fail))?\s*$",
    re.I,
)

# Format D (Direct weighted score, no name): e.g. "1,223 IT 25 1020 57 10.83"
# Used when column header is "Assessment Mark Out of N" (N < 100)
ROW_D = re.compile(
    r"^(?P<idx>[\d,]+)\s+(?P<reg>[A-Z]{2,4}\s+\d{2}\s+\d{4}\s+\d{2})\s+(?P<score>\d+(?:\.\d+)?)\s*$"
)

# Format A (Midterm with name, mark, score): e.g. "1,234 IT 25 1017 94 Jayasundara R.H. 82.66 16.532"
ROW_A = re.compile(
    r"^(?P<idx>[\d,]+)\s+(?P<reg>[A-Z]{2,4}\s\d{2}\s\d{4}\s\d{2})\s+(?P<name>.+?)"
    r"(?:\s+(?P<mark>\d+(?:\.\d+)?)\s+(?P<score>\d+(?:\.\d+)?))?\s*$"
)
ROW = ROW_A

# Header patterns commonly found in SLIIT exam sheets
SUBJECT_PATTERN_1 = re.compile(r"^(?P<title>.+?)\s*-\s*(?P<code>[A-Z]{2,4}\s*\d{4})\s*$", re.I)
SUBJECT_PATTERN_2 = re.compile(r"^(?P<code>[A-Z]{2,4}\s*\d{4})\s*-\s*(?P<title>.+?)\s*$", re.I)
EXAM_YEAR_PATTERN = re.compile(r"^(?:Examination\s*Type\s*:-\s*)?(?P<exam>[A-Za-z0-9\s]+?)\s*-\s*(?P<year>\d{4})\s*$", re.I)
MAX_WEIGHTAGE_PATTERN = re.compile(r"Out of\s+(?P<max>\d+)(?:\s*\(\s*(?P<weight>[^\)]+)\s*\))?", re.I)
CA_SUMMARY_HEADER = re.compile(r"\bCA\s+Total(?:\s*\(\s*%\s*\)|\s*%)?", re.I)
COMPACT_REG = re.compile(
    r"^(?P<degree>[A-Z]{2,4})(?P<year>\d{2})(?P<student>\d{4})(?P<suffix>\d{2})$",
    re.I,
)
CA_SUMMARY_VALUE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+|-)$")


def extract_metadata(header_text: str, pdf_path: Path) -> dict:
    """Extract subject code, subject title, exam type, year, and weightage from header text or filename."""
    meta = {
        "subject_code": "",
        "subject_title": "",
        "exam_type": "Assessment",
        "year": "",
        "max_mark": 100.0,
        "weightage": "",
    }

    lines = [line.strip() for line in header_text.splitlines() if line.strip()]
    for line in lines[:25]:
        if CA_SUMMARY_HEADER.search(line):
            meta["is_ca_summary"] = True

        if re.search(r"final\s*grades", line, re.I):
            meta["exam_type"] = "Final"
        m1 = SUBJECT_PATTERN_1.match(line)
        if m1 and not meta["subject_code"]:
            meta["subject_title"] = m1.group("title").strip()
            meta["subject_code"] = re.sub(r"\s+", "", m1.group("code").upper())
            continue

        m2 = SUBJECT_PATTERN_2.match(line)
        if m2 and not meta["subject_code"]:
            meta["subject_code"] = re.sub(r"\s+", "", m2.group("code").upper())
            meta["subject_title"] = m2.group("title").strip()
            continue

        me = EXAM_YEAR_PATTERN.match(line)
        if me and not meta["year"]:
            meta["exam_type"] = me.group("exam").strip()
            if re.fullmatch(r"CA Marks Detail Report", meta["exam_type"], re.I):
                meta["exam_type"] = "CA Summary"
            meta["year"] = me.group("year").strip()
            continue

        mw = MAX_WEIGHTAGE_PATTERN.search(line)
        if mw:
            try:
                meta["max_mark"] = float(mw.group("max"))
            except (ValueError, TypeError):
                pass
            if mw.group("weight"):
                meta["weightage"] = mw.group("weight").strip()

    if meta.get("is_ca_summary"):
        meta["exam_type"] = "CA Summary"
        meta["max_mark"] = 100.0
        meta["weightage"] = "100%"

    # If max_mark < 100 and weightage not explicitly given, infer it
    # If max_mark < 100 and weightage not explicitly given, infer it
    if meta["max_mark"] < 100 and not meta["weightage"]:
        meta["weightage"] = f"{int(meta['max_mark'])}%"

    # Fallback to filename if subject code not detected from header
    if not meta["subject_code"]:
        fn_match = re.search(r"([A-Z]{2,4}\s*\d{4})", pdf_path.stem, re.I)
        if fn_match:
            meta["subject_code"] = re.sub(r"\s+", "", fn_match.group(1).upper())
            if not meta["subject_title"]:
                meta["subject_title"] = meta["subject_code"]

    if not meta["subject_title"] and meta["subject_code"]:
        meta["subject_title"] = meta["subject_code"]

    if "mid" in pdf_path.stem.lower() and meta["exam_type"] == "Assessment":
        meta["exam_type"] = "Midterm"

    return meta


def _group_words_by_line(words):
    """Group positioned PDF words into visual lines."""
    lines = []
    for word in sorted(words, key=lambda item: (item["top"], item["x0"])):
        if not lines or abs(lines[-1][0]["top"] - word["top"]) > 4.0:
            lines.append([word])
        else:
            lines[-1].append(word)
    return lines


def _ca_total_column_x(words):
    header = " ".join(word["text"] for word in words)
    if not CA_SUMMARY_HEADER.search(header):
        return None

    total_word = next((word for word in words if re.match(r"^Total\b", word["text"], re.I)), None)
    ca_word = next((word for word in words if word["text"].strip().upper() == "CA"), None)
    if total_word:
        return total_word["x0"]
    if ca_word:
        return ca_word["x0"] + 16.0
    return None


def _parse_ca_summary_row(words, total_column_x, row_number):
    identity_word = next(
        (word for word in words if COMPACT_REG.fullmatch(word["text"].strip())),
        None,
    )
    if not identity_word or total_column_x is None:
        return None

    identity = COMPACT_REG.fullmatch(identity_word["text"].strip())
    reg = (
        f"{identity.group('degree').upper()} {identity.group('year')} "
        f"{identity.group('student')} {identity.group('suffix')}"
    )
    mark_word = min(
        (
            word for word in words
            if abs(word["x0"] - total_column_x) <= 40
            and CA_SUMMARY_VALUE.fullmatch(word["text"].strip())
        ),
        key=lambda word: abs(word["x0"] - total_column_x),
        default=None,
    )
    mark_text = mark_word["text"].strip() if mark_word else None
    mark = float(mark_text) if mark_text and mark_text != "-" else None

    identity_right = identity_word.get("x1", identity_word["x0"])
    name = " ".join(
        word["text"].strip()
        for word in sorted(words, key=lambda item: item["x0"])
        if identity_right < word["x0"] < total_column_x - 20
    ).strip()
    parts = reg.split()
    return {
        "no": row_number,
        "reg": reg,
        "batch": f"20{parts[1]}",
        "degree": parts[0],
        "name": name,
        "mark": mark,
        "score": None,
    }


def parse(pdf_path: Path, override_meta: dict = None):
    rows = []
    metadata = {}

    with pdfplumber.open(pdf_path) as pdf:
        # Extract metadata from the first page header
        first_page_text = pdf.pages[0].extract_text() or "" if pdf.pages else ""
        metadata = extract_metadata(first_page_text, pdf_path)

        if metadata.get("is_ca_summary"):
            total_column_x = None
            for page in pdf.pages:
                words = page.extract_words()
                lines = _group_words_by_line(words)
                page_total_column_x = next(
                    (
                        x
                        for line in lines
                        if (x := _ca_total_column_x(line)) is not None
                    ),
                    total_column_x,
                )
                if page_total_column_x is not None:
                    total_column_x = page_total_column_x

                for line in lines:
                    item = _parse_ca_summary_row(
                        line, total_column_x, len(rows) + 1
                    )
                    if item:
                        rows.append(item)
            if total_column_x is None:
                raise ValueError("Could not locate the CA Total column in this CA summary PDF.")
        else:
            for page in pdf.pages:
                for line in (page.extract_text() or "").splitlines():
                    l = line.strip()
                    mb = ROW_B.match(l)
                    mb_no = ROW_B_NOMARK.match(l) if not mb else None
                    mc = ROW_C.match(l) if not (mb or mb_no) else None
                    md = ROW_D.match(l) if not (mb or mb_no or mc) else None
                    ma = ROW_A.match(l) if not (mb or mb_no or mc or md) else None
                    m = mb or mb_no or mc or md or ma
                    if not m:
                        continue

                    reg = m.group("reg")
                    parts = reg.split()
                    batch = f"20{parts[1]}" if len(parts) > 1 and parts[1].isdigit() else "Unknown"
                    degree = parts[0] if len(parts) > 0 else "Unknown"

                    gd = m.groupdict()
                    name = gd.get("name")
                    name = name.strip() if name else ""

                    mark_val = gd.get("mark")
                    mark = float(mark_val) if (mark_val and mark_val != "-") else None

                    score_val = gd.get("score")
                    score = float(score_val) if score_val else None

                    grade = gd.get("grade")
                    status = gd.get("status")

                    # Format D: score IS the assessment mark (out of max_mark); normalize mark to 100
                    if m is md:
                        max_m = metadata.get("max_mark", 20.0) or 20.0
                        if score is not None:
                            raw_score = score
                            mark = round((raw_score * 100.0 / max_m), 2)
                            score = raw_score
                        name = ""
                        grade = None
                        status = None

                    item = {
                        "no": int(m.group("idx").replace(",", "")),
                        "reg": reg,
                        "batch": batch,
                        "degree": degree,
                        "name": name,
                        "mark": mark,
                        "score": score,
                    }
                    if grade:
                        item["grade"] = grade.strip()
                    if status:
                        item["status"] = status.strip()
                    rows.append(item)

    if override_meta:
        for k, v in override_meta.items():
            if v:
                metadata[k] = v

    return metadata, rows


def main():
    ap = argparse.ArgumentParser(
        description="Parse SLIIT marks-sheet and CA summary PDFs into dashboard data."
    )
    ap.add_argument("pdf", type=Path, help="Path to marks PDF file")
    ap.add_argument(
        "--anonymize",
        action="store_true",
        help="replace student names and mask registration numbers",
    )
    ap.add_argument("--subject-code", help="override subject code (e.g. IT2011, SE2020)")
    ap.add_argument("--subject-title", help="override subject title (e.g. 'Software Engineering')")
    ap.add_argument("--exam-type", help="override assessment type (e.g. 'Midterm', 'Final')")
    ap.add_argument("--weightage", help="override weightage (e.g. 20%%)")
    args = ap.parse_args()

    overrides = {
        "subject_code": args.subject_code,
        "subject_title": args.subject_title,
        "exam_type": args.exam_type,
        "weightage": args.weightage,
    }

    metadata, rows = parse(args.pdf, overrides)
    if not rows:
        sys.exit("No student rows found – is this the right PDF?")

    if args.anonymize:
        for r in rows:
            r["name"] = f"Student {r['no']}"
            r["reg"] = r["reg"][:6] + " ** **"

    absent = sum(r["mark"] is None for r in rows)
    metadata["total_students"] = len(rows)
    metadata["scored_students"] = len(rows) - absent
    metadata["absent_students"] = absent

    out = Path(__file__).parent
    payload = {
        "metadata": metadata,
        "records": rows,
    }

    # Save JSON and JS outputs
    (out / "data" / "marks.json").write_text(json.dumps(payload, indent=1))
    js_content = f"window.DATA = {json.dumps(payload)};\nwindow.MARKS = window.DATA.records;\n"
    (out / "web" / "data.js").write_text(js_content)

    print(
        f"Parsed {len(rows)} students for {metadata.get('subject_code', 'Subject')} - {metadata.get('subject_title', '')}"
    )
    print(f"({len(rows) - absent} with marks, {absent} absent/blank)")
    print(f"Assessment: {metadata.get('exam_type', '')} ({metadata.get('weightage', '')})")
    print("Wrote web/data.js and data/marks.json")


if __name__ == "__main__":
    main()
