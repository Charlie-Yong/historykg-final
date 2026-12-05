"""Audit official closure, merge and file edges separately from the first-answer score."""

import argparse
from pathlib import Path

from historykg.graph.store import GraphStore

from run_stage2 import NEO4J, WORKSPACE, read, write

CASES = (("BL2", 128, 141), ("BL7", 173, 174))

CYPHER = """
MATCH (i:HGEntity {dataset_id:$dataset,kind:'Issue',number:$issue})
      <-[cl:Closes {dataset_id:$dataset}]-
      (p:HGEntity {dataset_id:$dataset,kind:'PullRequest',number:$pr})
      -[ma:MergedAs {dataset_id:$dataset}]->
      (c:HGEntity {dataset_id:$dataset,kind:'Commit'})
      -[t:Touches {dataset_id:$dataset}]->
      (f:HGEntity {dataset_id:$dataset,kind:'File'})
RETURN i.number AS issue, p.number AS pr, c.sha AS sha, f.path AS path,
       cl.id AS closes, ma.id AS merged_as, t.id AS touches
ORDER BY f.path
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--attempt", default="first")
    parser.add_argument("--local", type=Path, default=WORKSPACE / ".local")
    parser.add_argument("--out", type=Path, default=WORKSPACE / "实验记录" / "stage2-综合实测与消融")
    args = parser.parse_args()
    run = args.local / "eval-stage2" / args.attempt / "E"
    output = {}
    with GraphStore({"neo4j_uri": NEO4J}) as graph:
        for qid, issue, pr in CASES:
            result = read(run / "kg_agent" / f"{qid}.json")["result"]
            chain = graph.run(CYPHER, dataset=result["dataset_id"], issue=issue, pr=pr)
            relation_ids = {edge["id"] for path in result["paths"] for edge in path["relations"]}
            all_cited = {eid for claim in result["claims"] for eid in claim["evidence_ids"]}
            graphql = [e for e in result["evidence"] if e["url"] == "https://api.github.com/graphql"]
            output[qid] = {
                "isolated_neo4j_chain": chain,
                "first_answer_returned": {column: any(x[column] in relation_ids for x in chain)
                                          for column in ("closes", "merged_as", "touches")},
                "graphql_evidence": [{"source_id": e["source_id"], "start": e["start"], "end": e["end"],
                                      "cited_in_claim": e["evidence_id"] in all_cited}
                                     for e in graphql],
            }
    write(args.out / "Blinker-官方链路核验.json", output)


if __name__ == "__main__":
    main()
