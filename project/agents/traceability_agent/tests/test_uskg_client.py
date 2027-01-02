"""USKGClient Cypher and row mapping, against a mocked Neo4j driver."""

from unittest.mock import MagicMock

from shared.schemas.traceability import TraceabilityLink
from shared.uskg.client import USKGClient


def make_client(rows=None, single=None):
    tx = MagicMock()
    tx.run.return_value = MagicMock()
    tx.run.return_value.__iter__.side_effect = lambda: iter([MagicMock(data=lambda r=r: r) for r in (rows or [])])
    tx.run.return_value.single.return_value = single
    session = MagicMock()
    session.execute_read.side_effect = lambda fn: fn(tx)
    session.execute_write.side_effect = lambda fn: fn(tx)
    driver = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    return USKGClient(driver=driver), tx


LINK = TraceabilityLink(
    source_id="R1", target_id="C1", link_type="requirement_to_code",
    confidence=0.9, justification="implements it", text_hash="abc",
)


def test_get_requirements_reads_requirement_nodes_only():
    client, tx = make_client(rows=[{"id": "R1", "type": "requirement", "text": "t", "props": {"id": "R1", "text": "t", "owner": "x"}}])
    (a,) = client.get_artifacts("requirement")
    query = tx.run.call_args[0][0]
    assert ":Requirement" in query and "CREATE" not in query and "MERGE" not in query
    assert (a.id, a.type, a.text, a.metadata) == ("R1", "requirement", "t", {"owner": "x"})


def test_get_code_entities_filters_by_kind():
    client, tx = make_client(rows=[{"id": "D1", "type": "design", "text": "d", "props": {}}])
    (a,) = client.get_artifacts("design")
    assert ":CodeEntity" in tx.run.call_args[0][0]
    assert tx.run.call_args[1] == {"type": "design", "project": None} and a.type == "design"


def test_rows_without_id_or_text_are_handled():
    client, _ = make_client(rows=[
        {"id": None, "type": "code", "text": "x", "props": {}},
        {"id": "C2", "type": "code", "text": None, "props": {}},
    ])
    assert [(a.id, a.text) for a in client.get_artifacts("code")] == [("C2", "")]


def test_write_link_merges_verified_trace_idempotently():
    client, tx = make_client(single={"written": 1})
    assert client.write_link(LINK) is True
    query, params = tx.run.call_args[0][0], tx.run.call_args[1]
    assert "MERGE (r)-[v:VERIFIED_TRACE]->(c)" in query
    assert "MATCH (r:Requirement" in query and "MATCH (r:Requirement {id: $source_id}), (c:CodeEntity" in query
    assert params["justification"] == "implements it" and params["status"] == "verified"


def test_write_link_returns_false_when_an_endpoint_is_missing():
    client, _ = make_client(single={"written": 0})
    assert client.write_link(LINK) is False


def test_mark_decayed_keeps_edge_and_creates_flag():
    client, tx = make_client(single={"flagged": 1})
    assert client.mark_decayed(LINK, 0.4, "no longer matches") is True
    query = tx.run.call_args[0][0]
    assert "status = 'decayed'" in query and "DecayFlag" in query and "HAS_DECAY" in query
    assert "DELETE" not in query


def test_get_traces_maps_properties():
    client, tx = make_client(rows=[{
        "source_id": "R1", "target_id": "C1",
        "props": {"confidence": 0.8, "justification": "j", "status": "decayed", "textHash": "h", "linkType": "requirement_to_code"},
    }])
    (link,) = client.get_traces(status="decayed")
    assert tx.run.call_args[1] == {"status": "decayed", "project": None}
    assert (link.status, link.confidence, link.text_hash) == ("decayed", 0.8, "h")


def test_project_filter_is_passed_to_the_queries():
    client, tx = make_client(rows=[])
    client.get_artifacts("requirement", project="itrust")
    assert tx.run.call_args[1] == {"project": "itrust"}
    client.get_traces(project="itrust")
    assert tx.run.call_args[1] == {"status": None, "project": "itrust"}
    client.list_projects()
    queries = [call[0][0] for call in tx.run.call_args_list[-2:]]
    assert "MATCH (n)" in queries[0] and ":Repository" in queries[1]
    assert not any("CREATE" in q or "MERGE" in q for q in queries)


def test_human_reviews_are_atomic_versioned_and_preserve_ai_confidence():
    from agents.traceability_agent.utils import content_hash
    from shared.schemas.traceability import Artifact
    req = Artifact(id='R1',type='requirement',text='Calculate BMI.')
    code = Artifact(id='C1',type='code',text='return weight / (height * height);')
    version = content_hash(req, code)
    for label, status in [('correct','verified'),('wrong','rejected'),('unsure','pending_review'),(None,'pending_review')]:
        client, tx = make_client(single={'requirement':req.text,'code':code.text,
                                        'props':{'textHash':version,'status':'pending_review','confidence':0.6}})
        assert client.review_link('p',req.id,code.id,label,version)['status'] == status
        query, params = tx.run.call_args[0][0], tx.run.call_args[1]
        assert params['status'] == status and params['hash'] == version
        assert 'SET v.confidence' not in query
        assert 'v.humanReview=$label' in query


def test_stale_or_wrong_project_review_cannot_change_status():
    import pytest
    client, tx = make_client(single={'requirement':'changed requirement','code':'new code',
                                    'props':{'textHash':'old','status':'pending_review','confidence':.6}})
    with pytest.raises(ValueError, match='changed'):
        client.review_link('p','R1','C1','wrong','old')
    assert tx.run.call_count == 1  # no decision write; transaction rolls back revision lock too
    client, tx = make_client(single=None)
    with pytest.raises(ValueError, match='no longer exists'):
        client.review_link('other','R1','C1','wrong','old')


def test_migration_preserves_current_human_approvals():
    from shared.uskg.client import _APPROVAL_MIGRATION_QUERY, validate_write_query
    validate_write_query(_APPROVAL_MIGRATION_QUERY)
    assert "v.humanReview,'') = 'correct'" in _APPROVAL_MIGRATION_QUERY
