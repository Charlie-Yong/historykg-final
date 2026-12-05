"""Import the two read-only frozen packages into a fresh Stage 2 Neo4j and SQLite index."""

import argparse
from pathlib import Path

from historykg import collector
from historykg.graph import load_dataset
from historykg.graph.store import GraphStore

from run_stage2 import NEO4J, REPOS, STAGE3_NEO4J, WORKSPACE, load_pool, write


def prepare(local, stage=2):
    runtime = local / f"eval-stage{stage}"
    db_path = runtime / "collector.sqlite3"
    if db_path.exists():
        raise ValueError("Evaluation index already exists; use a fresh local runtime")
    db = f"sqlite:///{db_path}"
    config = {"database_url": db, "neo4j_uri": STAGE3_NEO4J if stage == 3 else NEO4J}
    with GraphStore(config) as store:
        with store.driver.session() as session:
            count = session.run("MATCH (n) RETURN count(n) AS nodes").single()["nodes"]
        if count:
            raise ValueError("Evaluation requires an initially empty Neo4j")
    if collector.initialize_database(db)["status"] != "ok":
        raise ValueError("Could not initialize the evaluation SQLite index")
    for name, folder in REPOS.items():
        dataset = local / folder
        _, hashes = load_pool(dataset)
        result = load_dataset(dataset, config=config)
        write(runtime / f"import-{name}.json", result)
        if not result["graph_ready"] or not result["retrieval_ready"]:
            raise ValueError(f'{name} import failed: {result["error"]}')
        print(name, result["counts"], hashes, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, default=WORKSPACE / ".local")
    parser.add_argument("--stage", choices=[2, 3], type=int, default=2)
    args = parser.parse_args()
    prepare(args.local.resolve(), args.stage)


if __name__ == "__main__":
    main()
