"""MySQL 结构约定解析与只读校验。

复用演示初始化与回归使用的 `career/db/*.sql` 真实 DDL 文件，提取必要表、字段与索引/
外键结构。只读验证，不建表、不改表、不执行任何 DDL。
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
from pathlib import Path
from typing import Any

from career.demo_seed import DEMO_SCHEMA_FILES, _sql_statements


class SchemaContractError(RuntimeError):
    """数据库结构约定文件缺失、不可读或无法解析；不能静默缩减必要结构。"""


@dataclass(frozen=True)
class ColumnContract:
    name: str
    column_type: str
    nullable: bool


@dataclass(frozen=True)
class TableContract:
    name: str
    columns: dict[str, ColumnContract]
    primary_key: tuple[str, ...]
    indexes: dict[str, tuple[bool, tuple[str, ...]]]
    foreign_keys: dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]]


SCHEMA_FILES: tuple[Path, ...] = tuple(Path(path) for path in DEMO_SCHEMA_FILES)


def _split_top_level(text: str) -> list[str]:
    """按顶层逗号拆分 CREATE TABLE 定义；忽略括号/引号内的逗号。"""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    current: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if quote is not None:
            current.append(char)
            if char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    current.append(text[index + 1])
                    index += 1
                else:
                    quote = None
        elif char == "'" or char == '"' or char == chr(96):
            quote = char
            current.append(char)
        elif char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth -= 1
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return [part for part in parts if part]


def _matching_paren(text: str, start: int) -> int:
    """返回 text[start] 为左括号时对应的右括号下标。"""
    depth = 0
    quote: str | None = None
    index = start
    while index < len(text):
        char = text[index]
        if quote is not None:
            if char == quote:
                if index + 1 < len(text) and text[index + 1] == quote:
                    index += 1
                else:
                    quote = None
        elif char == "'" or char == '"' or char == chr(96):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise SchemaContractError("数据库结构约定文件中的 CREATE TABLE 语句括号不完整。")


def _column_list(text: str) -> tuple[str, ...]:
    names: list[str] = []
    for item in text.split(","):
        cleaned = item.strip().strip(chr(96)).strip()
        if cleaned:
            names.append(cleaned.lower())
    return tuple(names)


def _parse_columns(part: str) -> tuple[str, tuple[str, ...]]:
    match = re.search(r"\((.*)\)", part, re.DOTALL)
    if not match:
        raise SchemaContractError("数据库结构约定文件中的索引定义缺少字段列表。")
    return match.group(1), _column_list(match.group(1))


def _parse_table(statement: str) -> TableContract:
    match = re.match(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`?([A-Za-z0-9_]+)`?", statement.strip(), re.IGNORECASE)
    if not match:
        raise SchemaContractError("数据库结构约定文件包含无法识别的 SQL 语句。")
    table_name = match.group(1).lower()
    open_index = statement.find("(", match.end())
    if open_index < 0:
        raise SchemaContractError("数据库结构约定文件中的 CREATE TABLE 缺少字段定义。")
    close_index = _matching_paren(statement, open_index)
    body = statement[open_index + 1:close_index]
    columns: dict[str, ColumnContract] = {}
    primary_key: tuple[str, ...] = ()
    indexes: dict[str, tuple[bool, tuple[str, ...]]] = {}
    foreign_keys: dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]] = {}
    for raw_part in _split_top_level(body):
        part = " ".join(raw_part.split())
        upper = part.upper()
        if upper.startswith("PRIMARY KEY"):
            _, primary_key = _parse_columns(part)
            continue
        if upper.startswith("UNIQUE KEY") or upper.startswith("UNIQUE INDEX"):
            pieces = part.split(None, 2)
            rest = pieces[2] if len(pieces) > 2 else ""
            name_match = re.match(r"`?([A-Za-z0-9_]+)`?\s*(\()", rest)
            if not name_match:
                raise SchemaContractError("数据库结构约定文件中的唯一索引定义无法解析。")
            _, cols = _parse_columns(rest[name_match.start(2):])
            indexes[name_match.group(1).lower()] = (True, cols)
            continue
        if upper.startswith("KEY ") or upper.startswith("INDEX "):
            rest = part.split(None, 1)[1]
            name_match = re.match(r"`?([A-Za-z0-9_]+)`?\s*(\()", rest)
            if not name_match:
                raise SchemaContractError("数据库结构约定文件中的索引定义无法解析。")
            _, cols = _parse_columns(rest[name_match.start(2):])
            indexes[name_match.group(1).lower()] = (False, cols)
            continue
        if upper.startswith("CONSTRAINT "):
            fk_match = re.match(
                r"CONSTRAINT\s+`?([A-Za-z0-9_]+)`?\s+FOREIGN\s+KEY\s*\(([^)]*)\)\s+REFERENCES\s+`?([A-Za-z0-9_]+)`?\s*\(([^)]*)\)",
                part, re.IGNORECASE,
            )
            if fk_match:
                foreign_keys[fk_match.group(1).lower()] = (
                    _column_list(fk_match.group(2)),
                    fk_match.group(3).lower(),
                    _column_list(fk_match.group(4)),
                )
            continue
        column_match = re.match(r"`?([A-Za-z0-9_]+)`?\s+([A-Za-z]+)(\([^)]*\))?(\s+UNSIGNED)?(.*)$", part, re.IGNORECASE)
        if not column_match:
            raise SchemaContractError("数据库结构约定文件包含无法识别的字段定义。")
        name = column_match.group(1).lower()
        type_text = column_match.group(2).lower()
        if column_match.group(3):
            type_text += column_match.group(3).lower()
        if column_match.group(4):
            type_text += " unsigned"
        remainder = column_match.group(5) or ""
        columns[name] = ColumnContract(name=name, column_type=type_text, nullable="NOT NULL" not in remainder.upper())
    if not columns:
        raise SchemaContractError("数据库结构约定文件中的表没有可验证字段。")
    return TableContract(table_name, columns, primary_key, indexes, foreign_keys)


def load_schema_contract() -> dict[str, TableContract]:
    """从真实 DDL 文件读取完整结构约定；任何文件失败都抛 SchemaContractError。"""
    return _parse_schema(_schema_sources())


def _schema_sources() -> tuple[str, ...]:
    if not SCHEMA_FILES:
        raise SchemaContractError("数据库结构约定文件清单为空，无法验证必要结构。")
    sources = []
    for path in SCHEMA_FILES:
        try:
            sql = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise SchemaContractError("无法读取数据库结构约定文件，不能验证必要表结构。") from exc
        sources.append(sql)
    return tuple(sources)


def _parse_schema(sources: tuple[str, ...]) -> dict[str, TableContract]:
    tables: dict[str, TableContract] = {}
    for sql in sources:
        try:
            statements = _sql_statements(sql)
        except Exception as exc:
            raise SchemaContractError("数据库结构约定文件内容无法解析。") from exc
        if not statements:
            raise SchemaContractError("数据库结构约定文件为空，不能验证必要结构。")
        for statement in statements:
            contract = _parse_table(statement)
            if contract.name in tables:
                raise SchemaContractError("数据库结构约定文件包含重复表定义。")
            tables[contract.name] = contract
    if not tables:
        raise SchemaContractError("数据库结构约定文件没有可验证的表定义。")
    return tables


def required_mysql_tables() -> tuple[str, ...]:
    return _table_names(_schema_sources())


@lru_cache(maxsize=1)
def _table_names(sources: tuple[str, ...]) -> tuple[str, ...]:
    # 只缓存不可变表名，每次重新读取文件，内容变化时重新解析。
    return tuple(sorted(_parse_schema(sources)))


def _normalize_actual_columns(rows: list[Any]) -> dict[tuple[str, str], tuple[str, bool]]:
    columns: dict[tuple[str, str], tuple[str, bool]] = {}
    for row in rows:
        if isinstance(row, dict):
            table, column, column_type, nullable = row.get("TABLE_NAME"), row.get("COLUMN_NAME"), row.get("COLUMN_TYPE"), row.get("IS_NULLABLE")
        else:
            table, column, column_type, nullable = row[0], row[1], row[2], row[3]
        columns[(str(table).lower(), str(column).lower())] = (str(column_type).lower(), str(nullable).upper() == "YES")
    return columns


def _normalize_actual_indexes(rows: list[Any]) -> dict[str, dict[str, tuple[bool, tuple[str, ...]]]]:
    grouped: dict[tuple[str, str], dict[int, str]] = {}
    unique: dict[tuple[str, str], bool] = {}
    for row in rows:
        if isinstance(row, dict):
            table, index, non_unique, seq, column = row.get("TABLE_NAME"), row.get("INDEX_NAME"), row.get("NON_UNIQUE"), row.get("SEQ_IN_INDEX"), row.get("COLUMN_NAME")
        else:
            table, index, non_unique, seq, column = row[0], row[1], row[2], row[3], row[4]
        key = (str(table).lower(), str(index).lower())
        unique[key] = not bool(int(non_unique))
        grouped.setdefault(key, {})[int(seq)] = str(column).lower()
    result: dict[str, dict[str, tuple[bool, tuple[str, ...]]]] = {}
    for (table, index), values in grouped.items():
        result.setdefault(table, {})[index] = (unique[(table, index)], tuple(values[pos] for pos in sorted(values)))
    return result


def _normalize_actual_foreign_keys(rows: list[Any]) -> dict[str, dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]]]:
    grouped: dict[tuple[str, str], dict[int, tuple[str, str, str]]] = {}
    for row in rows:
        if isinstance(row, dict):
            table, name, column, seq, ref_table, ref_column = row.get("TABLE_NAME"), row.get("CONSTRAINT_NAME"), row.get("COLUMN_NAME"), row.get("ORDINAL_POSITION"), row.get("REFERENCED_TABLE_NAME"), row.get("REFERENCED_COLUMN_NAME")
        else:
            table, name, column, seq, ref_table, ref_column = row[0], row[1], row[2], row[3], row[4], row[5]
        grouped.setdefault((str(table).lower(), str(name).lower()), {})[int(seq)] = (str(column).lower(), str(ref_table).lower(), str(ref_column).lower())
    result: dict[str, dict[str, tuple[tuple[str, ...], str, tuple[str, ...]]]] = {}
    for (table, name), values in grouped.items():
        positions = [values[pos] for pos in sorted(values)]
        result.setdefault(table, {})[name] = (tuple(item[0] for item in positions), positions[0][1], tuple(item[2] for item in positions))
    return result


def validate_mysql_schema(
    contract: dict[str, TableContract],
    existing_tables: set[str],
    column_rows: list[Any],
    index_rows: list[Any],
    foreign_key_rows: list[Any],
) -> dict[str, list[str]]:
    """对比实际只读元数据与 DDL 约定；返回按类别分组的问题列表（全空即通过）。"""
    existing = {str(name).lower() for name in existing_tables}
    actual_columns = _normalize_actual_columns(column_rows)
    actual_indexes = _normalize_actual_indexes(index_rows)
    actual_foreign_keys = _normalize_actual_foreign_keys(foreign_key_rows)
    issues: dict[str, list[str]] = {
        "missing_tables": sorted(set(contract) - existing),
        "missing_columns": [],
        "column_type_mismatches": [],
        "nullability_mismatches": [],
        "index_mismatches": [],
        "foreign_key_mismatches": [],
    }
    for table_name, table in contract.items():
        for column in table.columns.values():
            actual = actual_columns.get((table_name, column.name))
            if actual is None:
                issues["missing_columns"].append(f"{table_name}.{column.name}")
                continue
            actual_type, actual_nullable = actual
            if actual_type != column.column_type:
                issues["column_type_mismatches"].append(f"{table_name}.{column.name}: 期望 {column.column_type}，实际 {actual_type}")
            if actual_nullable != column.nullable:
                issues["nullability_mismatches"].append(f"{table_name}.{column.name}")
        actual_table_indexes = actual_indexes.get(table_name, {})
        if table.primary_key:
            primary = actual_table_indexes.get("primary")
            if primary is None or primary[0] is not True or primary[1] != table.primary_key:
                issues["index_mismatches"].append(f"{table_name}.primary_key")
        for index_name, (unique, columns) in table.indexes.items():
            actual_index = actual_table_indexes.get(index_name)
            if actual_index is None or actual_index[0] != unique or actual_index[1] != columns:
                issues["index_mismatches"].append(f"{table_name}.{index_name}")
        actual_fks = actual_foreign_keys.get(table_name, {})
        for name, (columns, ref_table, ref_columns) in table.foreign_keys.items():
            actual_fk = actual_fks.get(name)
            if actual_fk is None or actual_fk != (columns, ref_table, ref_columns):
                issues["foreign_key_mismatches"].append(f"{table_name}.{name}")
    return issues


__all__ = [
    "ColumnContract",
    "TableContract",
    "SchemaContractError",
    "SCHEMA_FILES",
    "load_schema_contract",
    "required_mysql_tables",
    "validate_mysql_schema",
]