"""按届核账的名册/换号 CSV 解析。

- 三学期在籍名册：student_id,major（表头固定，UTF-8 可带 BOM）。
- 相邻学期换号对照：old_id,new_id（表头固定）。

解析只做单文件内可判定的校验（表头、列数、非空、整数无关、同表重号/重复）；
换号端点缺失、一号多配等跨文件校验在 audit 模块用带文件名、行号的问题列表完成。
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass


class RosterCsvError(ValueError):
    """单份 CSV 自身格式问题（信息中已含行号）。"""


ROSTER_HEADER = ["student_id", "major"]
MAPPING_HEADER = ["old_id", "new_id"]


@dataclass(frozen=True)
class RosterRow:
    student_id: str
    major: str
    lineno: int          # CSV 物理行号（含表头，从 1 开始）


def _rows(text: str) -> list[list[str]]:
    reader = csv.reader(io.StringIO(text))
    return [r for r in reader if any(cell.strip() for cell in r)]


def _check_header(rows: list[list[str]], expect: list[str], label: str):
    if not rows:
        raise RosterCsvError(f"{label} 为空")
    header = [c.strip().lower() for c in rows[0]]
    if header != expect:
        raise RosterCsvError(
            f"{label} 表头必须是 {','.join(expect)}，实际为: "
            + ",".join(rows[0]))


def parse_roster_csv(text: str, label: str) -> list[RosterRow]:
    """解析一份在籍名册，返回带物理行号的行列表。

    同一学期内学号重号在此直接报错（重号学生无法唯一接续）。
    """
    rows = _rows(text)
    _check_header(rows, ROSTER_HEADER, label)
    out: list[RosterRow] = []
    seen: dict[str, int] = {}
    for lineno, row in enumerate(rows[1:], start=2):
        if len(row) != 2:
            raise RosterCsvError(
                f"{label} 第 {lineno} 行应有 2 列，实际 {len(row)} 列")
        sid, major = (c.strip() for c in row)
        if not sid or not major:
            raise RosterCsvError(
                f"{label} 第 {lineno} 行学号与专业均不能为空")
        if sid in seen:
            raise RosterCsvError(
                f"{label} 学号 {sid} 重号：第 {seen[sid]} 行与第 {lineno} 行")
        seen[sid] = lineno
        out.append(RosterRow(sid, major, lineno))
    if not out:
        raise RosterCsvError(f"{label} 没有数据行")
    return out


@dataclass(frozen=True)
class MappingRow:
    old_id: str
    new_id: str
    lineno: int


def parse_mapping_csv(text: str, label: str) -> list[MappingRow]:
    """解析一份换号对照，返回带物理行号的行列表。

    同一对照内 old_id 重复、new_id 重复（一号多配/多号一配）在此直接报错。
    """
    rows = _rows(text)
    _check_header(rows, MAPPING_HEADER, label)
    out: list[MappingRow] = []
    seen_old: dict[str, int] = {}
    seen_new: dict[str, int] = {}
    for lineno, row in enumerate(rows[1:], start=2):
        if len(row) != 2:
            raise RosterCsvError(
                f"{label} 第 {lineno} 行应有 2 列，实际 {len(row)} 列")
        old_id, new_id = (c.strip() for c in row)
        if not old_id or not new_id:
            raise RosterCsvError(
                f"{label} 第 {lineno} 行换号两端学号均不能为空")
        if old_id in seen_old:
            raise RosterCsvError(
                f"{label} 旧号 {old_id} 一号多配：第 {seen_old[old_id]} 行"
                f"与第 {lineno} 行")
        if new_id in seen_new:
            raise RosterCsvError(
                f"{label} 新号 {new_id} 被多条换号占用："
                f"第 {seen_new[new_id]} 行与第 {lineno} 行")
        seen_old[old_id] = lineno
        seen_new[new_id] = lineno
        out.append(MappingRow(old_id, new_id, lineno))
    if not out:
        raise RosterCsvError(f"{label} 没有数据行")
    return out
