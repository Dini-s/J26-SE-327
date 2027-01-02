"""C4 reading Component 2 (Repository Intelligence) code files: ids, clone paths, project list, queries."""

from unittest.mock import MagicMock

from shared.uskg import c2_bridge
from shared.uskg.client import USKGClient, validate_write_query, _WRITE_QUERIES

REPO = "8db60cb6-1a2b-4c3d-9e8f-001122334455"


def make_client(rows_by_query):
    tx = MagicMock()

    def run(query, **params):
        result = MagicMock()
        rows = next((rows for key, rows in rows_by_query.items() if key in query), [])
        result.__iter__.side_effect = lambda: iter([MagicMock(data=lambda r=r: r) for r in rows])
        return result

    tx.run.side_effect = run
    session = MagicMock()
    session.execute_read.side_effect = lambda fn: fn(tx)
    driver = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    return USKGClient(driver=driver), tx


def test_code_file_ids_follow_c2_format():
    assert c2_bridge.split_code_file_id(f"{REPO}::src/main/App.java") == (REPO, "src/main/App.java")
    assert c2_bridge.split_code_file_id("petclinic:Owner.java") is None
    assert c2_bridge.split_code_file_id("NotHex::a.java") is None
    assert c2_bridge.split_code_file_id(f"{REPO}::") is None


def test_text_is_read_from_the_c2_clone_and_never_outside_it(tmp_path):
    clone = tmp_path / REPO / "src"
    clone.mkdir(parents=True)
    (clone / "Bmi.java").write_text("class Bmi { double bmi(double w, double h) { return w / (h * h); } }")
    (tmp_path / "secret.txt").write_text("outside")
    assert "class Bmi" in c2_bridge.read_code_file(f"{REPO}::src/Bmi.java", root=tmp_path)
    assert c2_bridge.read_code_file(f"{REPO}::../secret.txt", root=tmp_path) == ""
    assert c2_bridge.read_code_file(f"{REPO}::src/Missing.java", root=tmp_path) == ""
    assert c2_bridge.read_code_file("petclinic:Owner.java", root=tmp_path) == ""


def test_stored_text_wins_over_the_clone(tmp_path, monkeypatch):
    monkeypatch.setenv("C2_REPOSITORIES_DIR", str(tmp_path))
    (tmp_path / REPO).mkdir()
    (tmp_path / REPO / "A.java").write_text("from disk")
    assert c2_bridge.code_text(f"{REPO}::A.java", "stored") == "stored"
    assert c2_bridge.code_text(f"{REPO}::A.java", "") == "from disk"


def test_c2_repositories_become_projects_without_double_counting():
    rows = [{"project": "spring-petclinic", "requirements": 26, "code_entities": 37, "links": 5, "decayed": 0},
            {"project": REPO, "requirements": 19, "code_entities": 0, "links": 0, "decayed": 0}]
    merged = c2_bridge.merge_projects(rows, [{"project": REPO, "name": "bmi-calculator", "code_entities": 7},
                                             {"project": "a0b1", "name": "other", "code_entities": 3}])
    by_key = {row["project"]: row for row in merged}
    assert by_key[REPO]["requirements"] == 19 and by_key[REPO]["code_entities"] == 7 and by_key[REPO]["name"] == "bmi-calculator"
    assert by_key["a0b1"]["requirements"] == 0 and by_key["spring-petclinic"]["code_entities"] == 37


def test_client_reads_c2_code_files_with_text_from_the_clone(tmp_path, monkeypatch):
    monkeypatch.setenv("C2_REPOSITORIES_DIR", str(tmp_path))
    (tmp_path / REPO).mkdir()
    (tmp_path / REPO / "Bmi.java").write_text("class Bmi {}")
    row = {"id": f"{REPO}::Bmi.java", "type": "code", "text": "",
           "props": {"id": f"{REPO}::Bmi.java", "file_path": "Bmi.java", "project": REPO}}
    client, tx = make_client({"CodeFile": [row]})
    (artifact,) = client.get_artifacts("code", project=REPO)
    query = tx.run.call_args[0][0]
    assert "(n:CodeEntity)" in query and "(n:CodeFile)" in query and "NOT n:CodeEntity" in query
    assert "CREATE" not in query and "MERGE" not in query
    assert artifact.text == "class Bmi {}" and artifact.metadata["project"] == REPO


def test_writes_target_code_files_but_never_create_c2_types():
    for query in _WRITE_QUERIES:
        validate_write_query(query)
        assert "CodeEntity|CodeFile" in query or "VERIFIED_TRACE]->()" in query or "DecayFlag" in query
    for query in (c2_bridge.C2_CODE_FILES_QUERY, c2_bridge.C2_REPOSITORIES_QUERY, c2_bridge.C2_CODE_FILE_COUNT_QUERY):
        assert not any(word in query for word in ("CREATE", "MERGE", "SET ", "DELETE"))
