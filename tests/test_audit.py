"""按届核账 API 端到端测试：接续规则、整批校验、误纳核查、材料不入库。"""
import io
import json

import pytest
from fastapi.testclient import TestClient

# 与 samples/audit_2022_* 同构的小规模数据（21+21+21 名册行）
FLOWS_12 = """from_major,to_major,count
计算机,计算机,13
计算机,数学,2
数学,数学,5
数学,计算机,1
"""

FLOWS_23 = """from_major,to_major,count
计算机,计算机,12
计算机,数学,2
数学,数学,6
数学,计算机,1
"""

ROSTER_S1 = """student_id,major
C001,计算机
C002,计算机
C003,计算机
C004,计算机
C005,计算机
C006,计算机
C007,计算机
C008,计算机
C009,计算机
C010,计算机
C011,计算机
C012,计算机
C013,计算机
CM1,计算机
CM2,计算机
M001,数学
M002,数学
M003,数学
M004,数学
B008,数学
X001,数学
"""

ROSTER_S2 = """student_id,major
C001,计算机
C002,计算机
C003,计算机
C004,计算机
C005,计算机
C006,计算机
C007,计算机
C008,计算机
C009,计算机
D010,计算机
D011,计算机
C012,计算机
C013,计算机
CM1,数学
CM2,数学
M001,数学
M002,数学
M003,数学
M004,数学
B008,数学
T010,数学
"""

ROSTER_S3 = """student_id,major
C001,计算机
C002,计算机
C003,计算机
C004,计算机
C005,计算机
C006,计算机
C007,计算机
C008,计算机
C009,计算机
E010,计算机
C011,计算机
E011,计算机
C012,计算机
CM1,数学
CM2,数学
M001,数学
M002,数学
M003,数学
M004,数学
T010,计算机
Y001,数学
Z002,数学
"""

MAPPING_12 = """old_id,new_id
C010,D010
C011,D011
"""

MAPPING_23 = """old_id,new_id
D010,E010
D011,E011
"""


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "test.db"))
    from app.main import app
    with TestClient(app) as c:
        yield c


def _audit(client, cohort="2022", *, s1=ROSTER_S1, s2=ROSTER_S2, s3=ROSTER_S3,
           m12=MAPPING_12, m23=MAPPING_23):
    return client.post(
        f"/api/cohorts/{cohort}/audit",
        files={
            "roster_s1": ("roster_s1.csv", s1.encode(), "text/csv"),
            "roster_s2": ("roster_s2.csv", s2.encode(), "text/csv"),
            "roster_s3": ("roster_s3.csv", s3.encode(), "text/csv"),
            "mapping_1_2": ("mapping_1_2.csv", m12.encode(), "text/csv"),
            "mapping_2_3": ("mapping_2_3.csv", m23.encode(), "text/csv"),
        })


def _setup_cohort(client):
    r = client.post(
        "/api/cohorts/2022/flows",
        files={"file_1_2": ("f12.csv", FLOWS_12.encode(), "text/csv"),
               "file_2_3": ("f23.csv", FLOWS_23.encode(), "text/csv")})
    assert r.status_code == 201, r.text
    r = client.post("/api/cohorts/2022/supplements",
                    json={"items": [{"from_major": "数学", "to_major": "数学",
                                     "count": 5}]})
    assert r.status_code == 201, r.text


def _disc_by_pair(body, segment, pair):
    rows = [d for d in body["flow_discrepancies"]
            if d["segment"] == segment
            and (d["from_major"], d["to_major"]) == pair]
    assert len(rows) == 1
    return rows[0]


# ---------- 接续与核账主路径 ----------

def test_audit_happy_path(client):
    _setup_cohort(client)
    r = _audit(client)
    assert r.status_code == 200, r.text
    body = r.json()
    link = body["linkage"]
    assert link["full_three_semester"] == 18
    assert link["front_segment_only"] == 2     # B008、C013 中途离校
    assert link["back_segment_only"] == 1      # T010 晚入学
    assert link["single_semester"] == 4        # X001 / C011(s3) / Y001 / Z002
    assert link["mappings_applied"] == {"s1_s2": 2, "s2_s3": 2}
    # 同号接续数（去掉换号占用学号后的共有学号）
    assert link["same_id_links"] == {"s1_s2": 18, "s2_s3": 17}


def test_audit_linkage_counts_against_rosters(client):
    _setup_cohort(client)
    body = _audit(client).json()
    # 18 全程 + 2 前段 + 1 后段 + 4 单期 = 25 个分支；节点 21+21+21=63
    assert body["linkage"]["components_total"] == 25


def test_audit_flow_discrepancies(client):
    _setup_cohort(client)
    body = _audit(client).json()

    # 前段：计->计 生效 13、全程 12，差 1 == 只接本段 1（C013）-> 命中列行号
    d = _disc_by_pair(body, "s1_s2", ("计算机", "计算机"))
    assert d["effective_count"] == 13 and d["full_count"] == 12
    assert d["difference"] == 1 and d["segment_only_students"] == 1
    assert d["suspect_inclusions"]["matches_rule"] is True
    students = d["suspect_inclusions"]["students"]
    assert len(students) == 1
    lines = {(x["semester"], x["lineno"]) for x in students[0]["roster_lines"]}
    # C013 在 s1/s2 名册均为第 14 行
    assert lines == {(1, 14), (2, 14)}
    assert students[0]["student_ids"] == {"1": "C013", "2": "C013"}

    # 前段：数->数 生效 5、全程 4，差 1 == 只接本段 1（B008）-> 命中
    d = _disc_by_pair(body, "s1_s2", ("数学", "数学"))
    assert d["effective_count"] == 5 and d["full_count"] == 4
    assert d["suspect_inclusions"]["matches_rule"] is True
    students = d["suspect_inclusions"]["students"]
    assert len(students) == 1
    lines = {(x["semester"], x["lineno"]) for x in students[0]["roster_lines"]}
    # B008 在 s1/s2 名册均为第 21 行
    assert lines == {(1, 21), (2, 21)}

    # 前段：数->计 生效 1、全程 0，只接本段 0 -> 不命中、不列学生
    d = _disc_by_pair(body, "s1_s2", ("数学", "计算机"))
    assert d["effective_count"] == 1 and d["full_count"] == 0
    assert d["suspect_inclusions"]["matches_rule"] is False
    assert d["suspect_inclusions"]["students"] == []

    # 后段：数->计 生效 1、全程 0，差 1 == 只接本段 1（T010 晚入学）-> 命中
    d = _disc_by_pair(body, "s2_s3", ("数学", "计算机"))
    assert d["effective_count"] == 1 and d["full_count"] == 0
    assert d["suspect_inclusions"]["matches_rule"] is True
    students = d["suspect_inclusions"]["students"]
    assert len(students) == 1
    lines = {(x["semester"], x["lineno"]) for x in students[0]["roster_lines"]}
    # T010 在 s2 第 22 行、s3 第 21 行
    assert lines == {(2, 22), (3, 21)}
    assert students[0]["student_ids"] == {"2": "T010", "3": "T010"}

    # 后段：计->数 生效 2、全程 0，只接本段 0 -> 不命中
    d = _disc_by_pair(body, "s2_s3", ("计算机", "数学"))
    assert d["effective_count"] == 2 and d["full_count"] == 0
    assert d["suspect_inclusions"]["matches_rule"] is False


def test_audit_supplement_discrepancy(client):
    _setup_cohort(client)
    body = _audit(client).json()
    rows = body["supplement_discrepancies"]
    assert rows == [{
        "from_major": "数学", "to_major": "数学",
        "effective_count": 5, "full_count": 4, "difference": 1,
    }]
    # 全程首末对数
    assert body["full_pair_counts"]["s1_s3"]["数学 -> 数学"] == 4
    assert body["full_pair_counts"]["s1_s3"]["计算机 -> 计算机"] == 12


def test_audit_no_discrepancy_when_tables_match(client):
    _setup_cohort(client)
    body = _audit(client).json()
    f12 = "\n".join(f"{k.split(' -> ')[0]},{k.split(' -> ')[1]},{v}"
                    for k, v in body["full_pair_counts"]["s1_s2"].items())
    f23 = "\n".join(f"{k.split(' -> ')[0]},{k.split(' -> ')[1]},{v}"
                    for k, v in body["full_pair_counts"]["s2_s3"].items())
    # 先把核定数改成全程值（原 5 与全程表不可同时成立，须先更正）
    r = client.post("/api/cohorts/2022/supplements",
                    json={"items": [{"from_major": "数学", "to_major": "数学",
                                     "count": 4}]})
    assert r.status_code == 201, r.text
    r = client.post("/api/cohorts/2022/flows",
                    files={"file_1_2": ("a.csv",
                                        f"from_major,to_major,count\n{f12}\n".encode(),
                                        "text/csv"),
                           "file_2_3": ("b.csv",
                                        f"from_major,to_major,count\n{f23}\n".encode(),
                                        "text/csv")})
    assert r.status_code == 201, r.text
    body = _audit(client).json()
    assert body["flow_discrepancies"] == []
    assert body["supplement_discrepancies"] == []


# ---------- 整批校验：退回并指出文件与行号 ----------

def test_audit_rejects_duplicate_id_in_roster(client):
    _setup_cohort(client)
    bad_s1 = ROSTER_S1.replace("X001,数学", "C001,数学")
    r = _audit(client, s1=bad_s1)
    assert r.status_code == 422
    detail = json.dumps(r.json()["detail"], ensure_ascii=False)
    assert "重号" in detail and "roster_s1.csv" in detail and "第 22 行" in detail


def test_audit_rejects_missing_mapping_endpoint(client):
    _setup_cohort(client)
    # 新号 E010 在 s3 名册缺失
    bad_s3 = ROSTER_S3.replace("E010,计算机\n", "")
    r = _audit(client, s3=bad_s3)
    assert r.status_code == 422
    detail = json.dumps(r.json()["detail"], ensure_ascii=False)
    assert "mapping_2_3.csv" in detail and "E010" in detail
    # 指出对应名册文件
    assert "roster_s3.csv" in detail


def test_audit_rejects_one_to_many_mapping(client):
    _setup_cohort(client)
    bad_m23 = MAPPING_23 + "D011,E099\n"
    r = _audit(client, m23=bad_m23)
    assert r.status_code == 422
    detail = json.dumps(r.json()["detail"], ensure_ascii=False)
    assert "一号多配" in detail and "mapping_2_3.csv" in detail


def test_audit_rejects_new_id_double_occupied(client):
    _setup_cohort(client)
    # 新号 E010 已被 D010 占用，再配 D099 -> E010：解析期即整批退回
    bad_m23 = MAPPING_23 + "D099,E010\n"
    r = _audit(client, m23=bad_m23)
    assert r.status_code == 422
    detail = json.dumps(r.json()["detail"], ensure_ascii=False)
    assert "被多条换号占用" in detail and "mapping_2_3.csv" in detail


def test_audit_collects_all_endpoint_problems(client):
    _setup_cohort(client)
    # 两个端点都缺失：一次性返回全部问题
    bad_m12 = "old_id,new_id\nGHOST1,GHOST2\n" + MAPPING_12
    r = _audit(client, m12=bad_m12)
    assert r.status_code == 422
    problems = r.json()["detail"]["problems"]
    assert len([p for p in problems if "GHOST1" in p or "GHOST2" in p]) == 2
    joined = json.dumps(problems, ensure_ascii=False)
    assert "mapping_1_2.csv 第 2 行" in joined


def test_audit_rejects_bad_header(client):
    _setup_cohort(client)
    bad = "sid,major\nC001,计算机\n"
    r = _audit(client, s1=bad)
    assert r.status_code == 422
    assert "表头" in r.text


# ---------- 换号占用时禁止同号接续 ----------

def test_audit_occupied_id_blocks_same_id_link(client):
    _setup_cohort(client)
    # s1/s2 同号 C002 在 s2 端被换号占用 -> 不得同号接续；
    # M1 -> M1 自环换号：两端被占用但由对照并为同一分支，链路不断。
    m12 = "old_id,new_id\nC001,C002\nM1,M1\n"
    m23 = "old_id,new_id\nM1,M1\n"
    s1 = ("student_id,major\nC001,计算机\nC002,计算机\nM1,数学\n"
          "M2,数学\nB1,数学\n")
    s2 = ("student_id,major\nC001,计算机\nC002,计算机\nM1,数学\n"
          "M2,数学\nB1,数学\n")
    s3 = ("student_id,major\nC001,计算机\nC002,计算机\nM1,数学\n"
          "M2,数学\nL1,数学\n")
    r = _audit(client, s1=s1, s2=s2, s3=s3, m12=m12, m23=m23)
    assert r.status_code == 200, r.text
    link = r.json()["linkage"]
    # 全程分支：M1（自环换号接续）、M2（三期同号接续）、C001（换号到 C002(s2)，
    # 但 s3 无占用，C001(s3) 与 C001(s2)?——C001(s2) 未被本段占用故同号接续到 s3）
    assert link["full_three_semester"] == 3
    # 前段同号接续仅 M2、B1：C001/C002/M1 均为换号端点被占用
    assert link["same_id_links"]["s1_s2"] == 2
    # C001s1-C002s2 只接前段（C002(s2) 被占用，不与 s3 的 C002 接续）
    assert link["front_segment_only"] == 1


def test_audit_cohort_without_flows_404(client):
    r = _audit(client, cohort="1999")
    assert r.status_code == 404


# ---------- 上传材料仅用于本次核账，不入库 ----------

def test_audit_uploads_are_not_persisted(client, tmp_path):
    _setup_cohort(client)
    assert _audit(client).status_code == 200
    # 库中届别数据不变：仍只有原 flows/supplements，无任何核账落库痕迹
    data = client.get("/api/cohorts/2022").json()
    assert data["total_students"] == 21
    assert set(data["flows_s1_s2"].values())
    assert data["supplements"] == {"数学 -> 数学": 5}
    # 数据库文件中不应出现名册学号
    db_file = tmp_path / "test.db"
    raw = db_file.read_bytes()
    for token in ("B008", "T010", "D010"):
        assert token.encode() not in raw


def test_audit_uses_single_snapshot(client):
    _setup_cohort(client)
    body1 = _audit(client).json()
    # 核账后补报变更核定数；再次核账应反映新快照，而两次答案各自自洽
    client.post("/api/cohorts/2022/supplements",
                json={"items": [{"from_major": "数学", "to_major": "数学",
                                 "count": 4}]})
    body2 = _audit(client).json()
    assert body1["supplement_discrepancies"][0]["effective_count"] == 5
    assert body2["supplement_discrepancies"] == []
