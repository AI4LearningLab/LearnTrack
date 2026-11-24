"""Neo4j GraphRepository (official `neo4j` driver). All values are passed as query parameters;
the only interpolated value is the validated integer path-length bound, which Cypher cannot
parameterise.

Node keys are domain-qualified (DECISION_LOG D-006). Constraints are created on `id`.
"""
from __future__ import annotations

from neo4j import Driver, GraphDatabase

from app.datasets.schemas import DomainPack

from .memory import select_shortest
from .repository import (
    ConceptNode,
    GraphCounts,
    GraphRepository,
    MisconceptionNode,
    PrerequisiteEdge,
    PrerequisitePath,
)

CONSTRAINTS = [
    "CREATE CONSTRAINT lt_domain_id IF NOT EXISTS FOR (n:Domain) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT lt_topic_id IF NOT EXISTS FOR (n:Topic) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT lt_concept_id IF NOT EXISTS FOR (n:Concept) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT lt_misconception_id IF NOT EXISTS FOR (n:Misconception) REQUIRE n.id IS UNIQUE",
]


class Neo4jGraphRepository(GraphRepository):
    def __init__(self, driver: Driver, database: str | None = None) -> None:
        self._driver = driver
        self._db = database

    @classmethod
    def connect(cls, uri: str, user: str, password: str) -> "Neo4jGraphRepository":
        return cls(GraphDatabase.driver(uri, auth=(user, password)))

    def close(self) -> None:
        self._driver.close()

    def _run(self, query: str, **params):
        records, _, _ = self._driver.execute_query(query, params, database_=self._db)
        return records

    def ensure_constraints(self) -> None:
        for q in CONSTRAINTS:
            self._run(q)

    def import_domain(self, pack: DomainPack, checksum: str) -> None:
        self.ensure_constraints()
        d = pack.domain
        with self._driver.session(database=self._db) as session:
            session.execute_write(self._write_pack, pack, d, checksum)

    @staticmethod
    def _write_pack(tx, pack: DomainPack, d, checksum: str) -> None:
        tx.run(
            "MERGE (d:Domain {id:$id}) SET d.name=$name, d.graph_version=$gv, d.checksum=$checksum",
            id=d.id, name=d.name, gv=d.graph_version, checksum=checksum,
        )
        tx.run(
            """UNWIND $topics AS t
               MATCH (d:Domain {id:$domain})
               MERGE (n:Topic {id:t.id}) SET n.local_id=t.local_id, n.name=t.name, n.domain_id=$domain
               MERGE (d)-[:HAS_TOPIC]->(n)""",
            domain=d.id,
            topics=[{"id": pack.qid(t.id), "local_id": t.id, "name": t.name} for t in pack.topics],
        )
        tx.run(
            """UNWIND $concepts AS k
               MATCH (t:Topic {id:k.topic_id})
               MERGE (c:Concept {id:k.id})
               SET c.local_id=k.local_id, c.domain_id=$domain, c.topic_id=k.topic_id, c.name=k.name,
                   c.learning_objective=k.objective, c.review_status=k.review_status,
                   c.graph_version=k.graph_version, c.source_urls=k.source_urls
               MERGE (t)-[:HAS_COMPONENT]->(c)""",
            domain=d.id,
            concepts=[
                {
                    "id": pack.qid(k.id), "local_id": k.id, "topic_id": pack.qid(k.topic_id), "name": k.name,
                    "objective": k.learning_objective, "review_status": k.review_status,
                    "graph_version": k.graph_version, "source_urls": k.source_urls,
                }
                for k in pack.concepts
            ],
        )
        tx.run(
            """UNWIND $mcs AS m
               MATCH (c:Concept {id:m.concept_id})
               MERGE (n:Misconception {id:m.id})
               SET n.local_id=m.local_id, n.concept_id=m.concept_id, n.claim=m.claim,
                   n.correction=m.correction, n.review_status=m.review_status, n.domain_id=$domain
               MERGE (n)-[:ABOUT]->(c)""",
            domain=d.id,
            mcs=[
                {
                    "id": pack.qid(m.id), "local_id": m.id, "concept_id": pack.qid(m.concept_id),
                    "claim": m.claim, "correction": m.correction, "review_status": m.review_status,
                }
                for m in pack.misconceptions
            ],
        )
        tx.run(
            """UNWIND $edges AS e
               MATCH (a:Concept {id:e.source}), (b:Concept {id:e.target})
               MERGE (a)-[r:PREREQUISITE_OF {scope:e.scope}]->(b)
               SET r.reason=e.reason, r.review_status=e.review_status, r.graph_version=$gv""",
            gv=d.graph_version,
            edges=[
                {
                    "source": pack.qid(e.source), "target": pack.qid(e.target), "scope": e.scope,
                    "reason": e.reason, "review_status": e.review_status,
                }
                for e in pack.relationships
                if e.type == "PREREQUISITE_OF"
            ],
        )

    def counts(self, domain_id: str) -> GraphCounts:
        rec = self._run(
            """OPTIONAL MATCH (d:Domain {id:$d})
               CALL (d) { OPTIONAL MATCH (t:Topic {domain_id:$d}) RETURN count(t) AS topics }
               CALL (d) { OPTIONAL MATCH (c:Concept {domain_id:$d}) RETURN count(c) AS concepts }
               CALL (d) { OPTIONAL MATCH (m:Misconception {domain_id:$d}) RETURN count(m) AS mcs }
               CALL (d) { OPTIONAL MATCH (:Concept)-[r:PREREQUISITE_OF]->(:Concept {domain_id:$d}) RETURN count(r) AS edges }
               RETURN count(d) AS domains, topics, concepts, mcs, edges""",
            d=domain_id,
        )[0]
        return GraphCounts(rec["domains"], rec["topics"], rec["concepts"], rec["mcs"], rec["edges"])

    def domain_info(self, domain_id: str) -> dict | None:
        recs = self._run("MATCH (d:Domain {id:$d}) RETURN d", d=domain_id)
        if not recs:
            return None
        d = recs[0]["d"]
        return {"id": d["id"], "name": d["name"], "graph_version": d["graph_version"], "checksum": d["checksum"]}

    @staticmethod
    def _concept(n) -> ConceptNode:
        return ConceptNode(
            id=n["id"], local_id=n["local_id"], domain_id=n["domain_id"], topic_id=n["topic_id"], name=n["name"],
            learning_objective=n["learning_objective"], review_status=n["review_status"],
            graph_version=n["graph_version"],
        )

    def get_concept(self, concept_id: str) -> ConceptNode | None:
        recs = self._run("MATCH (c:Concept {id:$id}) RETURN c", id=concept_id)
        return self._concept(recs[0]["c"]) if recs else None

    def list_concepts(self, domain_id: str, topic_id: str | None = None) -> list[ConceptNode]:
        recs = self._run(
            "MATCH (c:Concept {domain_id:$d}) WHERE $t IS NULL OR c.topic_id=$t RETURN c ORDER BY c.id",
            d=domain_id, t=topic_id,
        )
        return [self._concept(r["c"]) for r in recs]

    def misconceptions_for(self, concept_id: str) -> list[MisconceptionNode]:
        recs = self._run(
            "MATCH (m:Misconception)-[:ABOUT]->(:Concept {id:$id}) RETURN m ORDER BY m.id", id=concept_id
        )
        return [
            MisconceptionNode(m["id"], m["local_id"], m["concept_id"], m["claim"], m["correction"], m["review_status"])
            for m in (r["m"] for r in recs)
        ]

    def direct_prerequisites(self, concept_id: str, scope: str | None = None) -> list[PrerequisiteEdge]:
        recs = self._run(
            """MATCH (a:Concept)-[r:PREREQUISITE_OF]->(b:Concept {id:$id})
               WHERE $scope IS NULL OR r.scope=$scope
               RETURN a.id AS s, b.id AS t, r.scope AS scope, r.reason AS reason, r.review_status AS rs
               ORDER BY s, scope""",
            id=concept_id, scope=scope,
        )
        return [PrerequisiteEdge(r["s"], r["t"], r["scope"], r["reason"], r["rs"]) for r in recs]

    def prerequisite_paths(self, concept_id: str, max_depth: int) -> list[PrerequisitePath]:
        depth = int(max_depth)
        if depth < 1:
            return []
        recs = self._run(
            f"""MATCH p=(pre:Concept)-[:PREREQUISITE_OF*1..{depth}]->(t:Concept {{id:$id}})
                WHERE pre <> t
                RETURN [n IN nodes(p) | n.id] AS ids, [r IN relationships(p) | r.scope] AS scopes""",
            id=concept_id,
        )
        paths = []
        for r in recs:
            ids, scopes = r["ids"], r["scopes"]
            if len(set(ids)) != len(ids):
                continue  # simple paths only
            paths.append(PrerequisitePath(ids[0], len(scopes), tuple(ids[1:-1]), tuple(scopes)))
        return select_shortest(paths)

    def all_prerequisite_edges(self, domain_id: str) -> list[PrerequisiteEdge]:
        recs = self._run(
            """MATCH (a:Concept)-[r:PREREQUISITE_OF]->(b:Concept {domain_id:$d})
               RETURN a.id AS s, b.id AS t, r.scope AS scope, r.reason AS reason, r.review_status AS rs
               ORDER BY s, t""",
            d=domain_id,
        )
        return [PrerequisiteEdge(r["s"], r["t"], r["scope"], r["reason"], r["rs"]) for r in recs]

    def clear_domain(self, domain_id: str) -> None:
        self._run(
            """MATCH (n) WHERE (n:Domain AND n.id=$d) OR ((n:Topic OR n:Concept OR n:Misconception) AND n.domain_id=$d)
               DETACH DELETE n""",
            d=domain_id,
        )
