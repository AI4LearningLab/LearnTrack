"""One contract, two implementations: in-memory always runs; Neo4j runs against a live server."""
from __future__ import annotations

import pytest

from app.graph.memory import InMemoryGraphRepository


@pytest.fixture(params=["memory", pytest.param("neo4j", marks=pytest.mark.neo4j)])
def repo(request, loaded):
    if request.param == "memory":
        r = InMemoryGraphRepository()
    else:
        from app.graph.neo4j_repo import Neo4jGraphRepository

        drv = request.getfixturevalue("neo4j_driver")
        r = Neo4jGraphRepository(drv)
        r.clear_domain("DSA")
    r.import_domain(loaded.domain_pack, loaded.domain_checksum)
    yield r
    if request.param == "neo4j":
        r.clear_domain("DSA")


def test_counts(repo):
    c = repo.counts("DSA")
    assert (c.domains, c.topics, c.concepts, c.misconceptions, c.prerequisite_edges) == (1, 9, 20, 20, 18)


def test_reimport_is_idempotent(repo, loaded):
    repo.import_domain(loaded.domain_pack, loaded.domain_checksum)
    repo.import_domain(loaded.domain_pack, loaded.domain_checksum)
    c = repo.counts("DSA")
    assert (c.concepts, c.misconceptions, c.prerequisite_edges) == (20, 20, 18)


def test_domain_info_records_version_and_checksum(repo, loaded):
    info = repo.domain_info("DSA")
    assert info["graph_version"] == 1 and info["checksum"] == loaded.domain_checksum


def test_ids_are_domain_qualified(repo):
    c = repo.get_concept("DSA:D11")
    assert c.local_id == "D11" and c.topic_id == "DSA:SEARCHING" and c.name == "Iterative binary search implementation"
    assert repo.get_concept("D11") is None
    assert [m.id for m in repo.misconceptions_for("DSA:D10")] == ["DSA:M_D10"]


def test_edges_match_json_exactly(repo, loaded):
    expected = sorted((f"DSA:{e.source}", f"DSA:{e.target}", e.scope) for e in loaded.domain_pack.relationships)
    assert sorted((e.source, e.target, e.scope) for e in repo.all_prerequisite_edges("DSA")) == expected


def test_direct_prerequisites(repo):
    assert [e.source for e in repo.direct_prerequisites("DSA:D11")] == ["DSA:D10", "DSA:P01", "DSA:P02"]
    assert repo.direct_prerequisites("DSA:D04") == []


def test_scope_filter_d02_is_the_only_mixed_scope_target(repo):
    assert [e.source for e in repo.direct_prerequisites("DSA:D02", scope="LOOP_BASED_TRAVERSAL")] == ["DSA:P01"]
    assert [e.source for e in repo.direct_prerequisites("DSA:D02", scope="ARRAY_TRAVERSAL")] == ["DSA:P02"]
    mixed = [k.id for k in repo.list_concepts("DSA") if len({e.scope for e in repo.direct_prerequisites(k.id)}) > 1]
    assert mixed == ["DSA:D02"]


def test_two_hop_paths_e13_and_e12(repo):
    d09 = {p.prerequisite: p for p in repo.prerequisite_paths("DSA:D09", max_depth=2)}
    assert d09["DSA:D02"].hops == 1
    assert d09["DSA:P01"].hops == 2 and d09["DSA:P01"].via == ("DSA:D02",)
    assert d09["DSA:P01"].scopes == ("LOOP_BASED_TRAVERSAL", "ARRAY_LINEAR_SEARCH")
    d06 = {p.prerequisite: p.hops for p in repo.prerequisite_paths("DSA:D06", max_depth=2)}
    assert d06 == {"DSA:D05": 1, "DSA:P03": 2}
    assert {p.prerequisite for p in repo.prerequisite_paths("DSA:D09", max_depth=1)} == {"DSA:D02"}


def test_shortest_path_selected_when_multiple(repo):
    # D01 reaches D09 via P02 -> D02 (3 hops); P01 reaches D02 directly.
    paths = {p.prerequisite: p for p in repo.prerequisite_paths("DSA:D09", max_depth=3)}
    assert paths["DSA:D01"].hops == 3 and paths["DSA:D01"].via == ("DSA:P02", "DSA:D02")


def test_lookup_with_injection_like_id_is_inert(repo):
    assert repo.get_concept('DSA:D01"}) DETACH DELETE (n) //') is None
    assert repo.counts("DSA").concepts == 20


def test_topic_filter(repo):
    assert [c.local_id for c in repo.list_concepts("DSA", topic_id="DSA:TREES")] == ["D13", "D14", "D15", "D16"]
