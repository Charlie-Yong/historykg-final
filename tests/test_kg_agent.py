import json
from contextlib import nullcontext

import pytest

from historykg.contracts import QueryRequest_v1
from historykg.llm import gateway
from historykg.query import service
from historykg.query.agent import MAX_TOOL_CHARACTERS, investigate

from test_agent_tools import DATASET, frozen_agent_data, make_toolbox, toolbox


def tools(*calls, thought="查证"):
    return {"action": "call_tools", "thought_summary": thought,
            "calls": [{"tool": name, "args": args} for name, args in calls]}


def answer(*passages, gaps=None):
    return {"action": "final_answer", "thought_summary": "整理证据",
            "claims": [{"text": "冻结补丁写入新值。", "passages": list(passages)}] if passages else [],
            "gaps": gaps or []}


def payload(request):
    return json.loads(request["body"]["messages"][1]["content"])


def run(toolbox, tmp_path, script, max_steps=6):
    model_inputs = []

    def runner(request, *, budget, validator):
        state = payload(request)
        model_inputs.append(state)
        assert request["body"]["thinking"] == {"type": "enabled"}
        assert request["body"]["reasoning_effort"] == "low"
        assert request["config"]["max_input_bytes"] == 400_000
        parsed = next(script)(state)
        return {"status": "ok", "parsed": parsed, "run_id": request["run_id"],
                "new_requests": 1, "usage": {"prompt_tokens": 5, "completion_tokens": 2}}

    result = investigate(QueryRequest_v1(dataset_id=DATASET, question="时区改动是什么？"),
                         toolbox, config={}, output_root=tmp_path, runner=runner, max_steps=max_steps)
    return result, model_inputs


def test_multistep_agent_corrects_search_and_reads_graph_and_patch(toolbox, tmp_path):
    def retry_search(state):
        assert state["history"][-1]["results"][0]["items"] == []
        return tools(("search_graph", {"queries": ["timestamp"]}),
                     ("inspect_graph_entity", {"entity_refs": ["PR#7", "Issue#4"]}),
                     thought="换词并沿图核对相关提案")

    def inspect_patch(state):
        results = state["history"][-1]["results"]
        assert results[0]["items"][0]["ref"].startswith("PR#")
        assert any(row.get("edges") for row in results[1]["items"])
        return tools(("check_git_evidence", {"targets": ["PR#7"]}))

    def cite_patch(state):
        passage = next(row["passage"] for row in state["history"][-1]["results"][0]["items"]
                       if "diff --git" in row.get("passage", {}).get("quote", ""))
        return answer(passage["passage_id"])

    result, inputs = run(toolbox, tmp_path, iter([
        lambda _: tools(("search_graph", {"queries": ["no_such_term"]})),
        retry_search, inspect_patch, cite_patch,
    ]))
    assert len(inputs) == 4 and result["status"] == "ok"
    assert result["usage"]["prompt_tokens"] == 20 and result["usage"]["new_requests"] == 4
    assert result["paths"]
    trace = result["investigation_trace"]
    assert trace[1]["thought_summary"] == "换词并沿图核对相关提案"
    assert trace[1]["paths"] > 0 and trace[2]["new_evidence"] > 0
    eid, = result["claims"][0]["evidence_ids"]
    record = next(row for row in result["evidence"] if row["evidence_id"] == eid)
    source = toolbox.source_by_id[record["source_id"]]
    assert record["quote"] == source["text"][record["start"]:record["end"]]


def test_agent_repairs_invalid_number_once(toolbox, tmp_path):
    def corrected(state):
        assert "99999" in state["validation_feedback"]
        return answer(state["history"][-1]["results"][0]["items"][0]["passage"]["passage_id"])

    result, _ = run(toolbox, tmp_path, iter([
        lambda _: tools(("read_source", {"targets": ["File:src/clock.py"]})),
        lambda _: answer(99999),
        corrected,
    ]))
    assert result["status"] == "ok"
    retries = result["investigation_trace"][-1]["model_attempts"]
    assert len(retries) == 2 and "99999" in retries[0]["validation_error"]


def test_agent_forces_final_and_rejects_tools_in_final_round(toolbox, tmp_path):
    def forced(state):
        assert state["allowed_actions"] == ["final_answer"] and not state["tools"]
        return tools(("search_graph", {"queries": ["cache"]}))

    def repaired(state):
        assert "validation_feedback" in state
        return answer(gaps=["当前查阅范围内证据不足。"])

    result, _ = run(toolbox, tmp_path, iter([
        lambda _: tools(("search_graph", {"queries": ["cache"]})), forced, repaired,
    ]), max_steps=1)
    assert result["status"] == "empty"
    assert result["investigation_trace"][-1]["forced_final"]
    assert len(result["investigation_trace"][-1]["model_attempts"]) == 2


def test_text_agent_prompt_and_validation_hide_graph_tool(frozen_agent_data, tmp_path):
    toolbox = make_toolbox(frozen_agent_data, "text_agent")

    def first(state):
        assert "inspect_graph_entity" not in state["tools"]
        assert "decisions" not in state["inventory_scopes"]
        return tools(("inspect_graph_entity", {"entity_refs": ["PR#7"]}))

    def repaired(state):
        assert "未开放" in state["validation_feedback"]
        return answer(gaps=["没有已读证据。"])

    result, _ = run(toolbox, tmp_path, iter([first, repaired]))
    assert result["system"] == "A" and not result["paths"]
    assert not result["investigation_trace"][0]["tool_calls"]


def test_page_continuation_limits_output_and_hidden_ids_cannot_be_cited(toolbox, tmp_path):
    def cite_unseen(state):
        results = state["history"][-1]["results"]
        assert len(gateway.canonical(results)) <= MAX_TOOL_CHARACTERS
        result = results[0]
        assert "continuation" in result
        visible = {row["passage"]["passage_id"] for row in result["items"] if "passage" in row}
        hidden = next(part["passage_id"] for part in toolbox.evidence_pool if part["passage_id"]
                      not in visible and part["kind"] == "review_comment")
        return answer(hidden)

    def continue_reading(state):
        assert "未出现在" in state["validation_feedback"]
        token = state["history"][-1]["results"][0]["continuation"]
        return tools(("read_source", {"continuation": token}))

    def final(state):
        result = state["history"][-1]["results"][0]
        quote = next(row["passage"] for row in result["items"] if row.get("passage", {})
                     .get("kind") == "review_comment")
        return answer(quote["passage_id"])

    result, _ = run(toolbox, tmp_path, iter([
        lambda _: tools(("read_source", {"targets": ["PR#7"], "max_chars_per_target": 65000}),
                        *[("search_graph", {"queries": ["cache"]})] * 3),
        cite_unseen, continue_reading, final,
    ]))
    assert result["status"] == "ok"


def test_service_evidence_only_never_touches_gateway_or_expander(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("离线查证进入模型调用")

    def prepare(request, *, config, extra_terms, query_hints):
        assert {"timestamp", "timezone", "merge"} <= set(extra_terms)
        return {"status": "ok", "system": "B", "candidates": [], "paths": [], "path_evidence": [],
                "gaps": [], "timings_ms": {}, "timeline": [], "timeline_scope": None,
                "timeline_subject_ids": [], "dataset_dir": str(tmp_path)}

    monkeypatch.setattr(gateway, "run_request", forbidden)
    monkeypatch.setattr(service, "prepare_query", prepare)
    result = service.query({"dataset_id": DATASET, "question": "时间戳改成带时区后合并了吗？",
                            "filters": {"answer_mode": "evidence_only"}},
                           config={"query_expander": forbidden, "answerer": forbidden})
    assert result.status == "empty"
    assert result.model_extra["query_expansion"]["reason"] == "evidence_mode"


def test_service_defaults_to_agent_and_returns_queryresult(frozen_agent_data, monkeypatch):
    graph, scoped, directory, manifest = frozen_agent_data
    meta = {"manifest": manifest, "dataset_dir": directory, "retrieval_index": {"ready": True}}

    class Graph:
        def dataset_meta(self, _dataset):
            return None

        def snapshot(self, _dataset):
            return {**graph, **meta}

    monkeypatch.setattr(service, "GraphStore", lambda _: nullcontext(Graph()))
    monkeypatch.setattr(service, "verify_index", lambda *_args: scoped)

    def runner(request, *, budget, validator):
        history = payload(request)["history"]
        if not history:
            parsed = tools(("read_source", {"targets": ["File:src/clock.py"]}))
        else:
            parsed = answer(history[0]["results"][0]["items"][0]["passage"]["passage_id"])
        validator(parsed)
        return {"status": "ok", "parsed": parsed}

    result = service.query({"dataset_id": DATASET, "question": "源码是什么？"},
                           config={"agent_runner": runner})
    assert result.status == "ok"
    assert result.model_extra["query_mode"] == "kg_agent"
    assert len(result.model_extra["investigation_trace"]) == 2
    assert result.claims[0]["evidence_ids"] == [result.evidence[0]["evidence_id"]]


def test_agent_accepts_cited_answer_without_inspecting_graph_candidate(toolbox, tmp_path):
    def first_answer(state):
        page = state["history"][0]["results"][1]
        return answer(page["items"][0]["passage"]["passage_id"])

    result, model_inputs = run(toolbox, tmp_path, iter([
        lambda _: tools(("search_graph", {"queries": ["timestamp"]}),
                        ("read_source", {"targets": ["File:src/clock.py"]})),
        first_answer,
    ]))
    assert result["status"] == "ok" and result["claims"]
    assert len(model_inputs) == 2 and result["paths"] == []
