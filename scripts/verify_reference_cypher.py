"""Run the supplied concept_graph.cypher UNMODIFIED on an empty Neo4j and report counts.
Usage: python scripts/verify_reference_cypher.py <cypher> <uri> <user> <password>
Refuses to run on a non-empty database."""
import sys
from neo4j import GraphDatabase
path, uri, user, pw = sys.argv[1:5]
stmts = [s.strip() for s in open(path, encoding="utf-8").read().split(";\n") if s.strip()]
with GraphDatabase.driver(uri, auth=(user, pw)) as drv:
    n = drv.execute_query("MATCH (n) RETURN count(n) AS c").records[0]["c"]
    if n:
        sys.exit(f"refusing: database not empty ({n} nodes)")
    for s in stmts:
        drv.execute_query(s.rstrip(";"))
    q = lambda c: drv.execute_query(c).records[0][0]
    print(f"statements executed: {len(stmts)}")
    print("Domain:", q("MATCH (n:Domain) RETURN count(n)"), "Topic:", q("MATCH (n:Topic) RETURN count(n)"),
          "Concept:", q("MATCH (n:Concept) RETURN count(n)"), "Misconception:", q("MATCH (n:Misconception) RETURN count(n)"))
    print("HAS_TOPIC:", q("MATCH ()-[r:HAS_TOPIC]->() RETURN count(r)"), "HAS_COMPONENT:", q("MATCH ()-[r:HAS_COMPONENT]->() RETURN count(r)"),
          "ABOUT:", q("MATCH ()-[r:ABOUT]->() RETURN count(r)"), "PREREQUISITE_OF:", q("MATCH ()-[r:PREREQUISITE_OF]->() RETURN count(r)"))
    print("cycles in PREREQUISITE_OF:", q("MATCH p=(a:Concept)-[:PREREQUISITE_OF*1..20]->(a) RETURN count(p)"))
    for s in stmts:  # idempotency: run again
        drv.execute_query(s.rstrip(";"))
    print("after second run -> Concept:", q("MATCH (n:Concept) RETURN count(n)"), "PREREQUISITE_OF:", q("MATCH ()-[r:PREREQUISITE_OF]->() RETURN count(r)"))
