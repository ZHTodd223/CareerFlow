"""CSV / Excel 课程表解析与标准模板生成。

解析不是确认：这里仅生成可人工修订的原始字段，任何内容都不会直接写入日程。
时间字段支持文本与 Excel 原生时间；未知列、空行被忽略，坏行保留并附带可读提示。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
import csv
from io import BytesIO, StringIO
from pathlib import PurePath
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from career.schedule.course_models import (
    CourseEntryDraft,
    CourseFileError,
    PeriodTime,
    WeekPattern,
)

MAX_COURSE_FILE_BYTES = 5 * 1024 * 1024
MAX_COURSE_ROWS = 500
COURSE_HEADERS = [
    "课程名称", "星期", "开始时间", "结束时间", "开始节次", "结束节次",
    "上课地点", "起始周", "结束周", "周次模式", "指定周次",
]
FLAT_HEADERS = ["学期名称", "第一教学周起始日期", "时区", *COURSE_HEADERS]
PERIOD_HEADERS = ["节次", "开始时间", "结束时间"]

_FIELD_ALIASES = {
    "course_name": {"课程名称", "课程名", "课程"},
    "weekday": {"星期", "星期几", "上课星期"},
    "start_time": {"开始时间", "上课开始时间", "起始时间"},
    "end_time": {"结束时间", "上课结束时间"},
    "start_period": {"开始节次", "起始节次"},
    "end_period": {"结束节次"},
    "location": {"上课地点", "地点", "教室"},
    "start_week": {"起始周", "开始周", "起始教学周"},
    "end_week": {"结束周", "结束教学周"},
    "week_pattern": {"周次模式", "上课周次", "周次类型", "单双周"},
    "specific_weeks": {"指定周次", "周次"},
    "term_name": {"学期名称", "学期"},
    "first_week_start": {"第一教学周起始日期", "教学周起始日期", "第一周起始日期"},
    "timezone": {"时区"},
}
_REQUIRED_FIELDS = ("course_name", "weekday", "start_week", "end_week")
_WEEKDAYS = {
    "1": 1, "一": 1, "周一": 1, "星期一": 1, "monday": 1, "mon": 1,
    "2": 2, "二": 2, "周二": 2, "星期二": 2, "tuesday": 2, "tue": 2,
    "3": 3, "三": 3, "周三": 3, "星期三": 3, "wednesday": 3, "wed": 3,
    "4": 4, "四": 4, "周四": 4, "星期四": 4, "thursday": 4, "thu": 4,
    "5": 5, "五": 5, "周五": 5, "星期五": 5, "friday": 5, "fri": 5,
    "6": 6, "六": 6, "周六": 6, "星期六": 6, "saturday": 6, "sat": 6,
    "7": 7, "日": 7, "天": 7, "周日": 7, "周天": 7, "星期日": 7, "星期天": 7, "sunday": 7, "sun": 7,
}
_WEEK_PATTERNS = {
    "": WeekPattern.ALL, "每周": WeekPattern.ALL, "全周": WeekPattern.ALL, "all": WeekPattern.ALL,
    "单周": WeekPattern.ODD, "odd": WeekPattern.ODD,
    "双周": WeekPattern.EVEN, "even": WeekPattern.EVEN,
    "指定周次": WeekPattern.SPECIFIC, "指定周": WeekPattern.SPECIFIC, "specific": WeekPattern.SPECIFIC,
}


@dataclass
class ParsedCourseFile:
    entries: list[CourseEntryDraft] = field(default_factory=list)
    term_name: str = ""
    first_week_start: date | None = None
    timezone: str = "Asia/Shanghai"
    period_times: list[PeriodTime] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def _norm(value: object) -> str:
    return re.sub(r"\s+", "", "" if value is None else str(value)).lower()


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return str(value).strip()


def _clock_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    if isinstance(value, time):
        return value.strftime("%H:%M")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= float(value) < 1:
        minutes = int(round(float(value) * 24 * 60))
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    text = str(value).strip().replace("：", ":")
    match = re.fullmatch(r"(\d{1,2})[:：](\d{2})(?::\d{2})?", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    return text


def _date_value(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Excel 1900 日期序列；仅在工作表返回数值时使用。
        if 20000 <= float(value) <= 80000:
            return (datetime(1899, 12, 30) + timedelta(days=int(value))).date()
        return None
    text = str(value).strip().replace("年", "-").replace("月", "-").replace("日", "")
    text = text.replace("/", "-").replace(".", "-")
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _int_value(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip()
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def _weekday_value(value: object) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if float(value).is_integer():
            return int(value)
    text = str(value).strip().lower().replace("礼拜", "周")
    return _WEEKDAYS.get(text)


def _week_pattern_value(value: object) -> WeekPattern | None:
    key = "" if value is None else str(value).strip().lower()
    return _WEEK_PATTERNS.get(key)


def _specific_weeks(value: object) -> list[int]:
    if value is None or value == "":
        return []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = _int_value(value)
        return [] if number is None else [number]
    return [int(token) for token in re.findall(r"\d+", str(value))]


def _header_map(row: tuple[object, ...] | list[object]) -> dict[str, int]:
    normalized = [_norm(cell) for cell in row]
    mapping: dict[str, int] = {}
    for key, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if _norm(alias) in normalized:
                mapping[key] = normalized.index(_norm(alias))
                break
    return mapping


def _cell(row: tuple[object, ...] | list[object], header: dict[str, int], key: str) -> object:
    index = header.get(key)
    if index is None or index >= len(row):
        return None
    return row[index]


def _normalize_entry(
    raw: dict[str, object], row_number: int, messages: list[str]
) -> CourseEntryDraft:
    name = _text(raw.get("course_name"))
    weekday_raw = raw.get("weekday")
    weekday = _weekday_value(weekday_raw)
    if weekday is None and _text(weekday_raw):
        messages.append(f"第 {row_number} 行：无法识别星期“{_text(weekday_raw)}”，请改为周一至周日。")
    start_week = _int_value(raw.get("start_week"))
    end_week = _int_value(raw.get("end_week"))
    if start_week is None and _text(raw.get("start_week")):
        messages.append(f"第 {row_number} 行：起始周不是整数。")
    if end_week is None and _text(raw.get("end_week")):
        messages.append(f"第 {row_number} 行：结束周不是整数。")
    pattern_raw = raw.get("week_pattern")
    pattern = _week_pattern_value(pattern_raw)
    if pattern is None:
        messages.append(f"第 {row_number} 行：无法识别周次模式“{_text(pattern_raw)}”。")
    return CourseEntryDraft(
        course_name=name,
        weekday=weekday,
        start_time=_clock_text(raw.get("start_time")),
        end_time=_clock_text(raw.get("end_time")),
        start_period=_int_value(raw.get("start_period")),
        end_period=_int_value(raw.get("end_period")),
        location=_text(raw.get("location"))[:200],
        start_week=start_week,
        end_week=end_week,
        week_pattern=pattern,
        specific_weeks=_specific_weeks(raw.get("specific_weeks")),
    )


def _rows_from_sheet(rows: list[tuple[object, ...]], parsed: ParsedCourseFile, *, sheet_kind: str) -> None:
    if not rows:
        return
    if sheet_kind == "periods":
        for row_number, row in enumerate(rows, start=2):
            if not any(_text(cell) for cell in row):
                continue
            if _header_map(row).get("start_time") is not None and any(_norm(c) in {"节次", "序号"} for c in row):
                continue
            period = _int_value(row[0] if row else None)
            if period is None:
                parsed.messages.append(f"节次时间第 {row_number} 行：节次必须为正整数。")
                continue
            parsed.period_times.append(PeriodTime(
                period=period,
                start_time=_clock_text(row[1] if len(row) > 1 else None),
                end_time=_clock_text(row[2] if len(row) > 2 else None),
            ))
        return
    header = _header_map(rows[0])
    if not all(field in header for field in _REQUIRED_FIELDS):
        raise CourseFileError("课程表缺少必需列：课程名称、星期、起始周、结束周。")
    for row_number, row in enumerate(rows[1:], start=2):
        if not any(_text(cell) for cell in row):
            continue
        raw = {key: _cell(row, header, key) for key in _FIELD_ALIASES}
        if _text(raw.get("term_name")):
            parsed.term_name = _text(raw.get("term_name"))[:120]
        date_value = _date_value(raw.get("first_week_start"))
        if date_value is not None:
            parsed.first_week_start = date_value
        if _text(raw.get("timezone")):
            parsed.timezone = _text(raw.get("timezone"))[:64]
        if not _text(raw.get("course_name")) and not _text(raw.get("weekday")) and not _text(raw.get("start_time")):
            continue
        if len(parsed.entries) >= MAX_COURSE_ROWS:
            raise CourseFileError(f"课程行数超过上限（{MAX_COURSE_ROWS} 行），请拆分后导入。")
        parsed.entries.append(_normalize_entry(raw, row_number, parsed.messages))


def _parse_xlsx(data: bytes) -> ParsedCourseFile:
    parsed = ParsedCourseFile()
    try:
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise CourseFileError("Excel 文件无法打开，请确认它是有效的 .xlsx 文件。") from exc
    try:
        for sheet in workbook.worksheets:
            rows = [tuple(row) for row in sheet.iter_rows(values_only=True)]
            if len(rows) > MAX_COURSE_ROWS + 20 or any(len(row) > 40 for row in rows):
                raise CourseFileError("工作表行列数超过上限，请使用标准模板。")
            name = _norm(sheet.title)
            first = next((row for row in rows if any(_text(cell) for cell in row)), ())
            header = _header_map(first)
            if "课程" in name or "course" in name or ("course_name" in header and name not in {"学期信息", "节次时间"}):
                _rows_from_sheet(rows, parsed, sheet_kind="courses")
            elif "节次" in name or "period" in name or any(_norm(c) in {"节次", "序号"} for c in first):
                _rows_from_sheet(rows, parsed, sheet_kind="periods")
            elif "学期" in name or "说明" in name or "info" in name:
                for row in rows:
                    if len(row) < 2:
                        continue
                    key = _norm(row[0])
                    value = row[1]
                    if key in {_norm(a) for a in _FIELD_ALIASES["term_name"]}:
                        parsed.term_name = _text(value)[:120]
                    elif key in {_norm(a) for a in _FIELD_ALIASES["first_week_start"]}:
                        parsed.first_week_start = _date_value(value)
                    elif key == "时区":
                        parsed.timezone = _text(value)[:64] or parsed.timezone
        if not parsed.entries and not parsed.period_times and not parsed.term_name:
            # 没有按标题命中的工作表时，尝试把首张工作表当作扁平课程表。
            for sheet in workbook.worksheets:
                rows = [tuple(row) for row in sheet.iter_rows(values_only=True)]
                if rows and "course_name" in _header_map(rows[0]):
                    _rows_from_sheet(rows, parsed, sheet_kind="courses")
                    break
        if not parsed.entries and not parsed.period_times:
            raise CourseFileError("Excel 文件中未找到课程表工作表或表头，请使用标准模板。")
    finally:
        workbook.close()
    return parsed


def _decode_csv(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CourseFileError("CSV 文件编码无法识别，请使用 UTF-8 或 GB18030 编码。")


def _parse_csv(data: bytes) -> ParsedCourseFile:
    text = _decode_csv(data)
    if "\x00" in text:
        raise CourseFileError("CSV 文件包含二进制内容，请上传文本表格。")
    sample = text[:512]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(StringIO(text), dialect)
    try:
        rows = [tuple(row) for row in reader]
    except csv.Error as exc:
        raise CourseFileError("CSV 文件格式不完整，无法解析。") from exc
    if len(rows) > MAX_COURSE_ROWS + 60:
        raise CourseFileError("课程行数超过上限，请拆分后导入。")
    parsed = ParsedCourseFile()
    metadata_keys = {_norm(alias): key for key, aliases in _FIELD_ALIASES.items() for alias in aliases if key in {"term_name", "first_week_start", "timezone"}}
    period_header: dict[str, int] | None = None
    course_header: dict[str, int] | None = None
    course_header_row: tuple[object, ...] = tuple(COURSE_HEADERS)
    period_rows: list[tuple[object, ...]] = []
    course_rows: list[tuple[object, ...]] = []
    flat = False
    for row in rows:
        if not any(_text(cell) for cell in row):
            continue
        header = _header_map(row)
        first = _norm(row[0]) if row else ""
        if "course_name" in header:
            if course_header is not None:
                # 已进入课程区后遇到另一张表头（极少见），忽略重复表头。
                continue
            course_header = header
            course_header_row = tuple(row)
            flat = "term_name" in header
            continue
        if first in {"节次", "序号"} or ("start_time" in header and "period" not in header and first not in {"", "课程名称"} and len(row) >= 3 and _int_value(row[0]) is None):
            period_header = header
            continue
        if course_header is None:
            if first in metadata_keys and len(row) >= 2:
                key = metadata_keys[first]
                if key == "term_name":
                    parsed.term_name = _text(row[1])[:120]
                elif key == "first_week_start":
                    parsed.first_week_start = _date_value(row[1])
                else:
                    parsed.timezone = _text(row[1])[:64] or parsed.timezone
                continue
            if period_header is not None:
                period_rows.append(row)
                continue
            # 未识别的非空行先保留提示，不擅自跳过内容。
            if not flat:
                parsed.messages.append(f"未能识别的行：{_text(row[0])[:60]}")
            continue
        if period_header is not None and course_header is None:
            period_rows.append(row)
            continue
        course_rows.append(row)
    if period_rows:
        period_table = [tuple(PERIOD_HEADERS), *period_rows]
        _rows_from_sheet(period_table, parsed, sheet_kind="periods")
    if course_header is None:
        raise CourseFileError("CSV 文件缺少课程表表头，请使用标准模板。")
    if not all(field in course_header for field in _REQUIRED_FIELDS):
        raise CourseFileError("课程表缺少必需列：课程名称、星期、起始周、结束周。")
    # 课程区中若有元数据列（扁平 CSV），逐行读取；否则仅读课程列。
    _rows_from_sheet([course_header_row, *course_rows], parsed, sheet_kind="courses")
    return parsed


def parse_course_file(file_name: str, data: bytes) -> ParsedCourseFile:
    """解析 CSV 或 .xlsx；错误只说明文件问题，不产生正式课程表。"""
    if not data:
        raise CourseFileError("文件为空，请填写课程表后再导入。")
    if len(data) > MAX_COURSE_FILE_BYTES:
        raise CourseFileError("文件超过 5 MB 上限，请精简后导入。")
    suffix = PurePath(file_name or "").suffix.lower()
    if suffix == ".csv":
        return _parse_csv(data)
    if suffix == ".xlsx":
        return _parse_xlsx(data)
    raise CourseFileError("仅支持 .xlsx 和 .csv 课程表文件。")


def _style_header(sheet, row_number: int, count: int) -> None:
    fill = PatternFill("solid", fgColor="E8ECFF")
    for column in range(1, count + 1):
        cell = sheet.cell(row=row_number, column=column)
        cell.font = Font(bold=True, color="2B2F77")
        cell.fill = fill
        cell.alignment = Alignment(vertical="center")
    sheet.freeze_panes = sheet.cell(row=row_number + 1, column=1)
    sheet.auto_filter.ref = f"A{row_number}:{get_column_letter(count)}{row_number + 40}"


def build_template_xlsx() -> bytes:
    workbook = Workbook()
    info = workbook.active
    info.title = "学期信息"
    info.append(["学期名称", "2026-2027学年第一学期"])
    info.append(["第一教学周起始日期", date(2026, 9, 7)])
    info.append(["时区", "Asia/Shanghai"])
    info["A2"].number_format = "yyyy-mm-dd"
    info["B2"].number_format = "yyyy-mm-dd"
    info.column_dimensions["A"].width = 26
    info.column_dimensions["B"].width = 32
    periods = workbook.create_sheet("节次时间")
    periods.append(PERIOD_HEADERS)
    for index, (start, end) in enumerate([("08:00", "08:45"), ("08:55", "09:40"), ("10:00", "10:45"), ("10:55", "11:40")], start=1):
        periods.append([index, start, end])
    _style_header(periods, 1, 3)
    for column, width in zip("ABC", (10, 16, 16)):
        periods.column_dimensions[column].width = width
    courses = workbook.create_sheet("课程表")
    courses.append(COURSE_HEADERS)
    _style_header(courses, 1, len(COURSE_HEADERS))
    widths = (30, 10, 12, 12, 10, 10, 24, 10, 10, 14, 18)
    for index, width in enumerate(widths, start=1):
        courses.column_dimensions[get_column_letter(index)].width = width
    notes = workbook.create_sheet("填写说明")
    notes.append(["填写说明"])
    notes.append(["1. 先在“学期信息”填写学期名称、第一教学周起始日期（周一）和时区。"])
    notes.append(["2. “节次时间”可按所在学校作息修改；课程表可填写起止时间，也可只填起止节次。"])
    notes.append(["3. 周次模式支持：每周、单周、双周、指定周次。指定周次用逗号分隔，例如 1,3,5,9。"])
    notes.append(["4. 模板不含示例课程；每个课程占一行。导入后必须先人工核验，确认前不会写入日程。"])
    notes.column_dimensions["A"].width = 100
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def build_template_csv() -> bytes:
    buffer = StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["学期名称", "2026-2027学年第一学期"])
    writer.writerow(["第一教学周起始日期", "2026-09-07"])
    writer.writerow(["时区", "Asia/Shanghai"])
    writer.writerow([])
    writer.writerow(PERIOD_HEADERS)
    writer.writerows([[1, "08:00", "08:45"], [2, "08:55", "09:40"], [3, "10:00", "10:45"], [4, "10:55", "11:40"]])
    writer.writerow([])
    writer.writerow(COURSE_HEADERS)
    return buffer.getvalue().encode("utf-8-sig")


__all__ = [
    "ParsedCourseFile",
    "build_template_csv",
    "build_template_xlsx",
    "parse_course_file",
]