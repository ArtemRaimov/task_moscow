from __future__ import annotations
import argparse
import codecs
import re
import shutil
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

DATE_RE = re.compile(
    r"^\s*"
    r"(?P<year>\d{4})"
    r"(?P<sep>-?)"
    r"(?P<month>\d{2})"
    r"(?(sep)(?P=sep)|)"
    r"(?P<day>\d{2})"
    r"(?:"
    r"[ T]"
    r"(?P<hour>\d{2})"
    r"(?P<time_sep>:?)"
    r"(?P<minute>\d{2})"
    r"(?(time_sep)(?P=time_sep)|)"
    r"(?P<second>\d{2})"
    r")?"
    r"\s*$"
)

DATE_AT_END_RE = re.compile(
    r"(?P<date>"
    r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?"
    r"|\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"|\d{8}[ T]\d{2}:\d{2}:\d{2}"
    r"|\d{8}[ T]\d{6}"
    r"|\d{8}T\d{6}"
    r")\s*$"
)

@dataclass(slots=True)
class Person:
    full_name: str
    age: str
    address: str
    birth_date: str

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Read a text file with people data and print a formatted table"
    )
    parser.add_argument(
        "-i",
        "--input",
        required=True,
        help="Absolute/relative path to a file or a direct URL",
    )
    parser.add_argument(
        "--width",
        type=int,
        help="Optional console width override",
    )
    return parser.parse_args(argv)

def is_url(value: str) -> bool:
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

def open_input_stream(source: str):
    if is_url(source):
        return urllib.request.urlopen(source)
    return open(source, "rb")

def detect_encoding(sample: bytes, encoding_hint: str | None = None) -> str:
    if sample.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if sample.startswith(codecs.BOM_UTF16_LE) or sample.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"

    candidates = []
    if encoding_hint:
        candidates.append(encoding_hint)
    candidates.extend(["utf-8", "cp1251", "cp866", "koi8-r", "latin-1"])

    best_encoding = "utf-8"
    best_score = float("-inf")

    for encoding in dict.fromkeys(candidates):
        try:
            text = sample.decode(encoding, errors="replace")
        except LookupError:
            continue
        score = score_decoded_text(text)
        if score > best_score:
            best_score = score
            best_encoding = encoding

    return best_encoding

def score_decoded_text(text: str) -> int:
    cyrillic = sum("\u0400" <= char <= "\u04ff" for char in text)
    lowercase_cyrillic = sum("\u0430" <= char <= "\u044f" or char == "ё" for char in text.lower())
    letters = sum(char.isalpha() for char in text)
    separators = text.count("\t") + text.count("\n")
    replacement = text.count("\ufffd")
    control = sum(char < " " and char not in "\n\r\t" for char in text)
    mojibake_pairs = len(re.findall(r"[РС][\u0400-\u04ff]", text))
    latin_mojibake = text.count("Ð") + text.count("Ñ")
    return (
        cyrillic * 5
        + lowercase_cyrillic * 3
        + letters
        + separators * 2
        - replacement * 20
        - control * 20
        - mojibake_pairs * 6
        - latin_mojibake * 4
    )

def maybe_fix_mojibake(text: str) -> str:
    markers = ("РЎ", "РЋ", "Сѓ", "Ð", "Ñ")
    original_marker_count = sum(text.count(marker) for marker in markers)
    if original_marker_count == 0 and "\xa0" not in text:
        return text

    candidates = []
    queue = [text]
    seen = {text}

    while queue and len(seen) < 10:
        current = queue.pop(0)
        candidates.append(current)
        for src_encoding in ("cp1251", "latin-1"):
            try:
                transformed = current.encode(src_encoding, errors="ignore").decode(
                    "utf-8", errors="ignore"
                )
            except UnicodeError:
                continue
            if transformed and transformed not in seen:
                seen.add(transformed)
                queue.append(transformed)

    best_variant = text
    best_score = (original_marker_count, float("inf"))
    for candidate in candidates:
        candidate_marker_count = sum(candidate.count(marker) for marker in markers)
        score = score_decoded_text(candidate)
        candidate_key = (candidate_marker_count, -score)
        if candidate_key < best_score:
            best_variant = candidate
            best_score = candidate_key

    return best_variant.replace("\xa0", "")

def iter_decoded_lines(stream: BinaryIO, encoding_hint: str | None = None) -> Iterator[str]:
    sample = stream.read(65536)
    encoding = detect_encoding(sample, encoding_hint=encoding_hint)
    decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
    buffered = ""

    for chunk in _iter_chunks(stream, sample):
        buffered += decoder.decode(chunk)
        lines = buffered.splitlines(keepends=True)
        buffered = ""
        for line in lines:
            if line.endswith(("\n", "\r")):
                yield line.rstrip("\r\n")
            else:
                buffered = line

    buffered += decoder.decode(b"", final=True)
    if buffered:
        yield buffered.rstrip("\r\n")

def _iter_chunks(stream: BinaryIO, first_chunk: bytes) -> Iterator[bytes]:
    if first_chunk:
        yield first_chunk
    while True:
        chunk = stream.read(65536)
        if not chunk:
            return
        yield chunk

def iter_people(source: str) -> Iterator[Person]:
    with open_input_stream(source) as stream:
        encoding_hint = None
        headers = getattr(stream, "headers", None)
        if headers is not None:
            encoding_hint = headers.get_content_charset()

        for line in iter_decoded_lines(stream, encoding_hint=encoding_hint):
            fixed_line = maybe_fix_mojibake(line)
            for chunk in re.split(r"\\r\\n|\\n|\\r", fixed_line):
                person = parse_person_line(chunk)
                if person is not None:
                    yield person

def parse_person_line(line: str) -> Person | None:
    cleaned = maybe_fix_mojibake(line).strip()
    if not cleaned:
        return None

    cleaned = cleaned.replace("\xa0", " ")
    date_match = DATE_AT_END_RE.search(cleaned)
    if date_match:
        raw_date = date_match.group("date")
        body = cleaned[: date_match.start()].rstrip()
    else:
        raw_date = ""
        body = cleaned

    parts = [part.strip() for part in re.split(r"\t+", body) if part.strip()]

    if len(parts) < 2:
        return None

    full_name = parts[0]
    middle = " ".join(parts[1:]).strip()

    age = ""
    address = middle

    if parts[1].isdigit():
        age = parts[1]
        address = " ".join(parts[2:]).strip()
    else:
        match = re.match(r"^(?P<age>\d{1,3})\s+(?P<address>.+)$", middle)
        if match:
            age = match.group("age")
            address = match.group("address").strip()
        elif len(parts) >= 3:
            age = parts[1] if parts[1].isdigit() else ""
            address = " ".join(parts[2:] if age else parts[1:]).strip()

    return Person(
        full_name=normalize_spaces(full_name),
        age=age,
        address=normalize_spaces(address),
        birth_date=normalize_date(raw_date),
    )

def normalize_spaces(value: str) -> str:
    return re.sub(r"\s{2,}", " ", value).strip()

def normalize_date(raw_value: str) -> str:
    value = raw_value.strip()
    match = DATE_RE.match(value)
    if not match:
        return value

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    hour = int(match.group("hour") or 0)
    minute = int(match.group("minute") or 0)
    second = int(match.group("second") or 0)

    if month > 12:
        month, day = day, month

    try:
        normalized = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"
    return normalized.strftime("%Y-%m-%d %H:%M:%S")

def truncate(value: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(value) <= width:
        return value
    if width <= 3:
        return value[:width]
    return value[: width - 3] + "..."

def render_table(
    people: Iterable[Person], title: str = "Список людей", width: int | None = None
) -> str:
    rows = [
        {
            "ФИО": person.full_name,
            "Возраст": person.age,
            "Адрес": person.address,
            "Дата": person.birth_date,
        }
        for person in people
    ]

    columns = ["ФИО", "Возраст", "Адрес", "Дата"]
    if width is None:
        width = shutil.get_terminal_size((120, 30)).columns
    width = max(width, 40)

    border_width = width - 2
    title = truncate(title, border_width)

    content_width = width - (3 * len(columns) + 1)
    widths = calculate_column_widths(rows, columns, content_width)

    lines = [
        "+" + "-" * border_width + "+",
        "|" + title.center(border_width) + "|",
        "+" + "-" * border_width + "+",
        render_row({column: column for column in columns}, columns, widths),
        render_separator(widths),
    ]

    for row in rows:
        lines.append(render_row(row, columns, widths))

    lines.append("+" + "-" * border_width + "+")
    return "\n".join(lines)

def calculate_column_widths(
    rows: list[dict[str, str]], columns: list[str], content_width: int
) -> list[int]:
    minimums = {"ФИО": 10, "Возраст": 3, "Адрес": 12, "Дата": 19}
    desired = {
        column: max(
            minimums[column],
            len(column),
            max((len(row[column]) for row in rows), default=0),
        )
        for column in columns
    }

    widths = [minimums[column] for column in columns]
    remaining = content_width - sum(widths)

    if remaining < 0:
        return squeeze_widths(widths, content_width)

    while remaining > 0:
        progressed = False
        for index, column in enumerate(columns):
            if widths[index] < desired[column]:
                widths[index] += 1
                remaining -= 1
                progressed = True
                if remaining == 0:
                    break
        if not progressed:
            for index in (2, 0, 3, 1):
                widths[index] += 1
                remaining -= 1
                if remaining == 0:
                    break

    return widths

def squeeze_widths(widths: list[int], target_sum: int) -> list[int]:
    result = widths[:]
    floor = [4, 2, 4, 6]
    while sum(result) > target_sum:
        changed = False
        for index in (2, 0, 3, 1):
            if result[index] > floor[index] and sum(result) > target_sum:
                result[index] -= 1
                changed = True
        if not changed:
            break
    return result

def render_separator(widths: list[int]) -> str:
    return "+" + "+".join("-" * (width + 2) for width in widths) + "+"

def render_row(row: dict[str, str], columns: list[str], widths: list[int]) -> str:
    cells = []
    for column, width in zip(columns, widths):
        cells.append(" " + truncate(row[column], width).ljust(width) + " ")
    return "|" + "|".join(cells) + "|"

def default_title(source: str) -> str:
    if is_url(source):
        return f"Список людей: {source}"
    return f"Список людей: {Path(source).name}"

def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    table = render_table(
        iter_people(args.input),
        title=default_title(args.input),
        width=args.width,
    )
    print(table)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
