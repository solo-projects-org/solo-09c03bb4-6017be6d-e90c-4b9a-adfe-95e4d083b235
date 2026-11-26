"""按届核账核心：学号接续、全程学生统计与误纳核查。

接续规则（每段 = 相邻两个学期）：
- 换号对照中的每个 (旧号, 新号) 把两端节点并为同一学生；凡出现在换号
  端点中的学号即被换号“占用”。
- 同号接续：同一学号在该段两端名册都出现，且两端都未被换号占用，才并为
  同一学生；任一端被占用则不接续（该生由换号对照负责接续）。
- 每个 (学期, 学号) 节点每段至多有一个接续对象，故任一连通分支是一条
  最多含三个节点（每学期至多一个）的链。

整批校验（任一不过则本次核账整份退回，问题列表附文件名与行号）：
- 同一学期名册内学号重号（解析层）；
- 换号端点在对应学期名册中缺失；
- 一号多配/多号一配（解析层保证同文件内唯一，跨段端点分属不同学期不冲突）。

误纳核查：只接上本段的学生（前段 s1+s2 为“中途离校”，后段 s2+s3 为
“晚入学”）按专业对计数；仅当某专业对生效人数比全程人数多、且多出的
人数恰好等于该对只接上本段的学生数时，才列出这些学生的名册行号供复查。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .auditio import MappingRow, RosterRow


class AuditError(ValueError):
    """核账材料不满足整批校验，携带全部问题（含文件名与行号）。"""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass(frozen=True)
class Node:
    semester: int          # 1 / 2 / 3
    student_id: str
    major: str
    file: str
    lineno: int


@dataclass
class Component:
    nodes: dict[int, Node] = field(default_factory=dict)

    @property
    def semesters(self) -> set[int]:
        return set(self.nodes)


class _DSU:
    def __init__(self, items):
        self.parent = {x: x for x in items}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _pair_counts(components: list[Component], left: int, right: int):
    """统计同时含有 left/right 两学期节点的分支上，(左专业, 右专业) -> 人数，
    同时返回只含这两期（不含第三期）的分支明细，供误纳复查列行号。"""
    counts: dict[tuple[str, str], int] = {}
    only: dict[tuple[str, str], list[Component]] = {}
    for comp in components:
        if left in comp.nodes and right in comp.nodes:
            key = (comp.nodes[left].major, comp.nodes[right].major)
            counts[key] = counts.get(key, 0) + 1
            others = comp.semesters - {left, right}
            if not others:
                only.setdefault(key, []).append(comp)
    return counts, only


def reconcile(rosters: dict[int, list[RosterRow]],
              roster_files: dict[int, str],
              mappings: dict[str, list[MappingRow]],
              mapping_files: dict[str, str],
              flows12: dict[tuple[str, str], int],
              flows23: dict[tuple[str, str], int],
              supplements: dict[tuple[str, str], int]) -> dict:
    """执行接续与核账，返回报告 dict；材料不过整批校验时抛 AuditError。"""
    problems: list[str] = []

    # ---------- 1. 换号端点必须在对应学期名册中存在 ----------
    seg_semesters = {"s1_s2": (1, 2), "s2_s3": (2, 3)}
    roster_ids = {sem: {r.student_id for r in rows}
                  for sem, rows in rosters.items()}
    for seg, rows in mappings.items():
        left_sem, right_sem = seg_semesters[seg]
        fname = mapping_files[seg]
        for mr in rows:
            if mr.old_id not in roster_ids[left_sem]:
                problems.append(
                    f"{fname} 第 {mr.lineno} 行：旧号 {mr.old_id!r} "
                    f"在第 {left_sem} 学期名册（{roster_files[left_sem]}）"
                    "中缺失")
            if mr.new_id not in roster_ids[right_sem]:
                problems.append(
                    f"{fname} 第 {mr.lineno} 行：新号 {mr.new_id!r} "
                    f"在第 {right_sem} 学期名册（{roster_files[right_sem]}）"
                    "中缺失")
    if problems:
        raise AuditError(problems)

    # ---------- 2. 建节点与并查集 ----------
    nodes: dict[tuple[int, str], Node] = {}
    for sem, rows in rosters.items():
        for r in rows:
            nodes[(sem, r.student_id)] = Node(
                sem, r.student_id, r.major, roster_files[sem], r.lineno)
    dsu = _DSU(nodes.keys())
    occupied: dict[str, set[tuple[int, str]]] = {"s1_s2": set(),
                                                 "s2_s3": set()}
    mappings_applied = {"s1_s2": 0, "s2_s3": 0}
    for seg, rows in mappings.items():
        left_sem, right_sem = seg_semesters[seg]
        for mr in rows:
            a, b = (left_sem, mr.old_id), (right_sem, mr.new_id)
            occupied[seg].add(a)
            occupied[seg].add(b)
            dsu.union(a, b)
            mappings_applied[seg] += 1

    # ---------- 3. 同号接续：两端都未被本段换号占用 ----------
    same_id_links = {"s1_s2": 0, "s2_s3": 0}
    for seg, (left_sem, right_sem) in seg_semesters.items():
        common = roster_ids[left_sem] & roster_ids[right_sem]
        for sid in sorted(common):
            a, b = (left_sem, sid), (right_sem, sid)
            if a not in occupied[seg] and b not in occupied[seg]:
                dsu.union(a, b)
                same_id_links[seg] += 1

    # ---------- 4. 汇总连通分支 ----------
    grouped: dict = {}
    for key, node in nodes.items():
        root = dsu.find(key)
        comp = grouped.get(root)
        if comp is None:
            comp = Component()
            grouped[root] = comp
        # 同一分支每学期至多一个节点（每段每节点仅一个接续对象）
        comp.nodes[node.semester] = node
    components = list(grouped.values())

    full = [c for c in components if c.semesters == {1, 2, 3}]
    front_only = [c for c in components if c.semesters == {1, 2}]
    back_only = [c for c in components if c.semesters == {2, 3}]
    single = [c for c in components if len(c.semesters) == 1]

    full_12, _ = _pair_counts(full, 1, 2)
    full_23, _ = _pair_counts(full, 2, 3)
    full_13: dict[tuple[str, str], int] = {}
    for comp in full:
        key = (comp.nodes[1].major, comp.nodes[3].major)
        full_13[key] = full_13.get(key, 0) + 1
    _, front_only_detail = _pair_counts(front_only, 1, 2)
    _, back_only_detail = _pair_counts(back_only, 2, 3)

    # ---------- 5. 对两份去向表逐专业对核出入 + 误纳核查 ----------
    def flow_rows(seg, effective, full_counts, only_detail):
        keys = set(effective) | set(full_counts) | set(only_detail)
        out = []
        for key in sorted(keys):
            eff = effective.get(key, 0)
            ful = full_counts.get(key, 0)
            if eff == ful:
                continue
            only_n = len(only_detail.get(key, ()))
            delta = eff - ful
            matches = delta > 0 and delta == only_n
            students = []
            if matches:
                for comp in sorted(only_detail[key],
                                   key=lambda c: min(n.lineno
                                                     for n in c.nodes.values())):
                    students.append({
                        "student_ids": {str(s): n.student_id
                                        for s, n in sorted(comp.nodes.items())},
                        "roster_lines": [
                            {"semester": n.semester, "file": n.file,
                             "lineno": n.lineno, "major": n.major}
                            for n in sorted(comp.nodes.values(),
                                            key=lambda n: n.semester)],
                    })
            out.append({
                "segment": seg,
                "from_major": key[0],
                "to_major": key[1],
                "effective_count": eff,
                "full_count": ful,
                "difference": delta,
                "segment_only_students": only_n,
                "suspect_inclusions": {
                    "rule": "生效人数 - 全程人数 == 只接上本段学生数（且为正）",
                    "matches_rule": matches,
                    "students": students,
                },
            })
        return out

    discrepancies = (
        flow_rows("s1_s2", flows12, full_12, front_only_detail)
        + flow_rows("s2_s3", flows23, full_23, back_only_detail))

    # ---------- 6. 对已核定首末人数逐专业对核出入 ----------
    supplement_rows = []
    for key in sorted(supplements):
        eff = supplements[key]
        ful = full_13.get(key, 0)
        if eff != ful:
            supplement_rows.append({
                "from_major": key[0],
                "to_major": key[1],
                "effective_count": eff,
                "full_count": ful,
                "difference": eff - ful,
            })

    return {
        "linkage": {
            "components_total": len(components),
            "full_three_semester": len(full),
            "front_segment_only": len(front_only),
            "back_segment_only": len(back_only),
            "single_semester": len(single),
            "mappings_applied": mappings_applied,
            "same_id_links": same_id_links,
        },
        "flow_discrepancies": discrepancies,
        "supplement_discrepancies": supplement_rows,
        "full_pair_counts": {
            "s1_s2": {f"{s} -> {d}": n for (s, d), n in sorted(full_12.items())},
            "s2_s3": {f"{s} -> {d}": n for (s, d), n in sorted(full_23.items())},
            "s1_s3": {f"{s} -> {d}": n for (s, d), n in sorted(full_13.items())},
        },
    }
