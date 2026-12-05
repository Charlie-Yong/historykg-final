"""UI contract tests use explicit synthetic backend responses, never project answers."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app/main.py")
JOB = dict(contract_version="1.4.1", job_id="a" * 32, repo="example/toy",
           profile_version="toy_v1", dataset_id="toy_v1", status="ready", stage="index_graph",
           created_at="2026-10-30T00:00:00Z", updated_at="2026-10-30T00:00:00Z",
           counts={"sources": 1}, coverage={"complete_units": 1}, gaps=[], usage={},
           artifacts={}, error=None, resume_from=None)
EVIDENCE = dict(evidence_id="toy-evidence", dataset_id="toy_v1", source_id="toy-source",
                start=0, end=12, quote="toy evidence", url="https://example.invalid/toy")


def result(status="ok", claims=None):
    return dict(contract_version="1.4.1", dataset_id="toy_v1",
                query={"question": "开发示例问题"}, status=status,
                claims=claims if claims is not None else [
                    {"text": "合成结论一", "evidence_ids": ["toy-evidence"]},
                    {"text": "合成结论二", "evidence_ids": ["toy-evidence"]}],
                evidence=[EVIDENCE], paths=[], gaps=["仅合成开发示例"], timings_ms={},
                error={"code": "synthetic_error"} if status == "error" else None)


def agent_result():
    value = result()
    value["query"]["filters"] = {"answer_mode": "kg_agent"}
    value["query_mode"] = "kg_agent"
    value["timings_ms"] = {"total": 12_345.0}
    value["usage"] = {
        "new_requests": 3,
        "actual_requests": 4,
        "prompt_tokens": 120,
        "completion_tokens": 30,
    }
    value["paths"] = [{
        "entity_ids": ["pr326", "commit326"],
        "relation_ids": ["merged326"],
        "entities": [
            {"id": "pr326", "type": "PullRequest", "properties": {"number": 326}},
            {"id": "commit326", "type": "Commit",
             "properties": {"sha": "6ebe1acaab06a76c31d00668f9a8d44d9c4a2e5b"}},
        ],
        "relations": [{
            "id": "merged326", "from_id": "pr326", "to_id": "commit326",
            "type": "MergedAs", "evidence_ids": [EVIDENCE["evidence_id"]],
        }],
    }]
    value["investigation_trace"] = [
        {
            "step": 1,
            "thought_summary": "先查打包配置迁移的 PR 与文件变化",
            "tool_calls": [{
                "tool": "search_graph",
                "args": {"queries": ["pyproject", "setup.cfg"]},
                "entities": 4,
                "paths": 1,
                "passages": 0,
                "duration_ms": 18.4,
            }],
            "paths": 1,
            "new_evidence": 0,
            "duration_ms": 910.2,
        },
        {
            "step": 2,
            "thought_summary": "精读补丁并核对最早正式版",
            "tool_calls": [
                {
                    "tool": "check_git_evidence",
                    "args": {"targets": ["PR#326"], "include_patch": True},
                    "entities": 2,
                    "paths": 1,
                    "passages": 2,
                    "duration_ms": 41.7,
                },
                {
                    "tool": "read_source",
                    "args": {"targets": ["PR#326"]},
                    "entities": 1,
                    "paths": 0,
                    "passages": 1,
                    "duration_ms": 12.1,
                },
            ],
            "paths": 1,
            "new_evidence": 3,
            "duration_ms": 3400.0,
        },
        {
            "step": 3,
            "thought_summary": "整理并逐字核验答案",
            "tool_calls": [],
            "paths": 0,
            "new_evidence": 0,
            "duration_ms": 120.0,
        },
    ]
    return value


def observed(job):
    test = AppTest.from_file(APP)
    test.session_state["job_id"] = job["job_id"]
    return test


@pytest.mark.parametrize("status", ["queued", "running", "blocked", "failed", "unsupported"])
def test_unready_job_does_not_offer_question(status):
    job = {**JOB, "status": status}
    with patch("app.backend.get", return_value=job), patch("app.backend.start") as start:
        test = observed(job).run()
        assert not test.exception
        assert [x.label for x in test.text_input] == ["仓库链接"]
        test.run()  # a page rerun only observes the persistent task
        start.assert_not_called()


@pytest.mark.parametrize("status", ["ready", "partial"])
def test_ready_and_partial_offer_question(status):
    job = {**JOB, "status": status}
    with patch("app.backend.get", return_value=job):
        test = observed(job).run()
        assert not test.exception
        assert len(test.text_input) == 2


def test_url_submit_and_refresh_use_same_task():
    with patch("app.backend.start", return_value=JOB) as start, \
         patch("app.backend.get", return_value=JOB) as get:
        test = AppTest.from_file(APP).run()
        test.text_input[0].set_value("https://github.com/example/toy")
        test.button[0].click().run()
        test.run()
        start.assert_called_once_with("https://github.com/example/toy")
        assert get.call_count >= 2
        assert test.query_params["job"] == JOB["job_id"]
        refreshed = AppTest.from_file(APP)
        refreshed.query_params["job"] = JOB["job_id"]
        refreshed.run()
        start.assert_called_once()


def test_resume_is_explicit_and_does_not_start():
    job = {**JOB, "status": "blocked"}
    with patch("app.backend.get", return_value=job), \
         patch("app.backend.resume", return_value=JOB) as resume, \
         patch("app.backend.start") as start:
        test = observed(job).run()
        next(b for b in test.button if b.label == "继续构建").click().run()
        resume.assert_called_once_with(job["job_id"])
        start.assert_not_called()


def test_frozen_classroom_can_ask_without_a_local_job(tmp_path, monkeypatch):
    manifest = {
        "dataset_id": JOB["dataset_id"], "repo": JOB["repo"],
        "profile_version": "full_history_v1", "sources": ["one"],
        "retrieved_at": "2026-11-16T06:31:18Z",
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_DEMO_DATASET_DIR", str(tmp_path))
    monkeypatch.delenv("HISTORYKG_REPLAY_FILE", raising=False)
    with patch("app.backend.get") as get, patch("app.backend.start") as start, \
         patch("app.backend.ask", return_value=result()) as ask:
        test = AppTest.from_file(APP).run()
        assert not test.exception
        test.text_input[0].set_value("2.0.1 是哪天出的？")
        test.button[0].click().run()
        assert not test.exception
        ask.assert_called_once_with(
            JOB["dataset_id"], "2.0.1 是哪天出的？", "search", answer_mode="kg_agent"
        )
        get.assert_not_called()
        start.assert_not_called()


def test_evidence_mode_displays_originals_as_lookup_results(tmp_path, monkeypatch):
    manifest = {
        "dataset_id": JOB["dataset_id"], "repo": JOB["repo"],
        "profile_version": "full_history_v1", "sources": ["one"],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_DEMO_DATASET_DIR", str(tmp_path))
    monkeypatch.delenv("HISTORYKG_REPLAY_FILE", raising=False)
    question = "PR #364 有没有真的合并？"
    value = result(claims=[])
    value["query"]["question"] = question
    value["query"]["filters"] = {"answer_mode": "evidence_only"}
    value["lookup_evidence_ids"] = [EVIDENCE["evidence_id"]]
    value["paths"] = [
        {
            "entity_ids": [f"p{number}", f"d{number}"],
            "relation_ids": [f"r{number}"],
            "entities": [
                {"id": f"p{number}", "type": "PullRequest", "properties": {"number": number}},
                {"id": f"d{number}", "type": "Developer", "properties": {}},
            ],
            "relations": [{
                "id": f"r{number}", "from_id": f"d{number}", "to_id": f"p{number}",
                "type": "Authored", "evidence_ids": [],
            }],
        }
        for number in (230, 364)
    ]
    with patch("app.backend.ask", return_value=value) as ask:
        page = AppTest.from_file(APP).run()
        page.radio[0].set_value("evidence_only").run()
        page.text_input[0].set_value(question)
        page.button[0].click().run()
        assert not page.exception
        ask.assert_called_once_with(
            JOB["dataset_id"], question, "search", answer_mode="evidence_only",
        )
        assert any(item.value == "原文查证" for item in page.subheader)
        assert any(item.value == EVIDENCE["quote"] for item in page.code)
        assert any("创建" in item.value and "#364" in item.value for item in page.markdown)
        assert not any("创建" in item.value and "#230" in item.value for item in page.markdown)


def test_build_form_uses_full_history_profile_with_provider_balance():
    from app import backend

    with patch.object(backend.pipeline, "load_config",
                      return_value={"budget": {"mode": "provider_balance"}}), \
         patch.object(backend.pipeline, "start_build") as start:
        backend.start("https://github.com/example/toy")
    assert start.call_args.args[0].profile == "full_history_v1"


def test_portable_config_defaults_to_low_reasoning_kg_agent():
    config = json.loads((ROOT / "demo/final/itsdangerous.example.json").read_text(encoding="utf-8"))
    assert config["agent"] == {"max_steps": 6, "reasoning_effort": "low"}
    assert config["budget"]["mode"] == "provider_balance"


def test_backend_normalizes_legacy_evidence_mode():
    from app import backend

    with patch.object(backend, "query") as query:
        query.return_value.model_dump.return_value = result()
        backend.ask("toy_v1", "问题", answer_mode="evidence")
    request = query.call_args.args[0]
    assert request.filters == {"answer_mode": "evidence_only"}


def test_task_link_switches_existing_session_and_clears_answer():
    other = {**JOB, "job_id": "b" * 32, "dataset_id": "other_dataset", "repo": "other/repo"}
    with patch("app.backend.get", side_effect=lambda jid: {JOB["job_id"]: JOB,
              other["job_id"]: other}[jid]) as get, patch("app.backend.start") as start:
        test = observed(JOB).run()
        test.session_state["answer"] = (JOB["dataset_id"], result())
        test.query_params["job"] = other["job_id"]
        test.run()
        assert not test.exception
        get.assert_called_with(other["job_id"])
        assert test.session_state["job_id"] == other["job_id"]
        assert "answer" not in test.session_state
        assert any(other["repo"] in x.value for x in test.subheader)
        assert not any("合成结论一" in x.value for x in test.markdown)
        start.assert_not_called()


def test_timeline_events_are_visible_with_evidence_numbers():
    response = result()
    response["timeline"] = [{"id": "event", "occurred_at": "2026-10-30T00:00:00Z",
                             "type": "MergedAs", "from_id": "pr", "to_id": "commit",
                             "evidence_ids": ["toy-evidence"]}]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response):
        test = observed(JOB).run()
        test.text_input[1].set_value("项目演化")
        test.selectbox[0].set_value("timeline")
        next(b for b in test.button if b.label == "查询").click().run()
        assert not test.exception
        rows = test.table[0].value
        assert rows.iloc[0]["事件类型"] == "MergedAs"
        assert rows.iloc[0]["时间"] == "2026-10-30T00:00:00Z"
        assert rows.iloc[0]["证据"] == "1"


@pytest.mark.parametrize("status, message", [
    ("ok", "查询已返回"), ("empty", "本次数据范围未返回可支持答案的记录"),
    ("unsupported", "当前资料或功能暂不支持这次请求"), ("error", "查询服务失败")])
def test_query_states_all_claims_and_evidence(status, message):
    response = result(status, claims=None if status == "ok" else [])
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response) as ask:
        test = observed(JOB).run()
        test.text_input[1].set_value("开发示例问题")
        next(b for b in test.button if b.label == "查询").click().run()
        assert not test.exception
        ask.assert_called_once_with(
            "toy_v1", "开发示例问题", "search", answer_mode="kg_agent"
        )
        rendered = "\n".join(x.value for x in test.markdown)
        notices = [x.value for category in [test.success, test.info, test.warning, test.error]
                   for x in category]
        assert message in notices
        if status == "ok":
            assert rendered.index("合成结论一") < rendered.index("合成结论二")
        assert any(x.value == "toy evidence" for x in test.code)
        assert any("toy_v1" in x.value for x in test.caption)
        test.run()
        ask.assert_called_once()  # rerun does not repeat the model call


def test_missing_decision_still_displays_real_chain():
    response = result("empty", [])
    response["paths"] = [{"entity_ids": ["p", "c"], "relation_ids": ["r"],
        "relations": [{"id": "r", "from_id": "p", "to_id": "c", "type": "MergedAs",
                       "method": "github_api", "evidence_ids": ["toy-evidence"]}]}]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response):
        test = observed(JOB).run()
        test.text_input[1].set_value("已有修改链")
        next(b for b in test.button if b.label == "查询").click().run()
        assert not test.exception
        assert any("MergedAs" in x.value for x in test.markdown)


def test_replay_never_invokes_online_services(tmp_path, monkeypatch):
    import json

    replay = tmp_path / "replay.json"
    replay.write_text(json.dumps({"recorded_at": "synthetic", "job": deepcopy(JOB),
                                  "queries": [result()]}), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_REPLAY_FILE", str(replay))
    with patch("app.backend.start") as start, patch("app.backend.ask") as ask:
        test = AppTest.from_file(APP).run()
        assert not test.exception
        assert any("重放" in x.value for x in test.warning)
        assert not test.text_input
        start.assert_not_called()
        ask.assert_not_called()


def test_replay_citations_target_their_own_response(tmp_path, monkeypatch):
    import json
    import re

    second = result()
    second["query"]["question"] = "另一个开发示例问题"
    replay = tmp_path / "two-responses.json"
    replay.write_text(json.dumps({"recorded_at": "synthetic", "job": JOB,
                                  "queries": [result(), second]}), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_REPLAY_FILE", str(replay))
    test = AppTest.from_file(APP).run()
    assert not test.exception
    rendered = "\n".join(x.value for x in test.markdown)
    anchors = re.findall(r'<a id="([^"]+)">', rendered)
    assert len(anchors) == len(set(anchors)) == 2
    assert all(f"](#{anchor})" in rendered for anchor in anchors)


def test_chain_edge_direction_comes_from_fact_not_traversal():
    from app.visuals import chain_chart, chain_rows, ordered_paths

    path = {
        "entity_ids": ["target", "source"], "relation_ids": ["edge"],
        "relations": [{
            "id": "edge", "type": "Imports", "from_id": "source", "to_id": "target",
            "evidence_ids": ["cited"],
        }],
    }
    assert ordered_paths([{"relation_ids": []}, path], [{"evidence_ids": ["cited"]}])[0] == path
    _, edges = chain_rows(path)
    assert edges[0]["direction"] == "triangle-up"
    assert edges[0]["from"] == "source" and edges[0]["to"] == "target"
    assert chain_chart(path).to_dict()["layer"]


def test_quick_demo_buttons_respect_answer_mode_and_kind(tmp_path, monkeypatch):
    manifest = {
        "dataset_id": JOB["dataset_id"],
        "repo": "pallets/itsdangerous",
        "profile_version": "full_history_v1",
        "sources": ["one"],
        "retrieved_at": "2026-11-16T06:31:18Z",
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_DEMO_DATASET_DIR", str(tmp_path))
    monkeypatch.delenv("HISTORYKG_REPLAY_FILE", raising=False)
    with patch("app.backend.ask", return_value=result()) as ask:
        test = AppTest.from_file(APP).run()
        assert not test.exception

        assert list(test.radio[0].proto.options) == [
            "智能图谱查证（默认推荐）", "快速单轮回答", "只查证据（可离线）",
        ]
        # Default graph investigation + quick demo button
        assert test.radio[0].value == "kg_agent"
        next(b for b in test.button if b.label == "决策原因").click().run()
        assert not test.exception
        ask.assert_called_with(
            JOB["dataset_id"], "为什么去掉 simplejson？", "search",
            answer_mode="kg_agent",
        )

        # Switch radio to offline evidence without submitting the form.
        test.radio[0].set_value("evidence_only").run()
        next(b for b in test.button if b.label == "改动追溯").click().run()
        assert not test.exception
        ask.assert_called_with(
            JOB["dataset_id"],
            "PR #372 改了哪些文件？哪个正式版包含？",
            "search",
            answer_mode="evidence_only",
        )

        # Switch back to fast and change kind without submitting the form
        test.radio[0].set_value("fast").run()
        test.selectbox[0].set_value("trace").run()
        next(b for b in test.button if b.label == "版本发布").click().run()
        assert not test.exception
        ask.assert_called_with(JOB["dataset_id"], "2.0.1 是哪天出的？", "trace",
                               answer_mode="fast")


def test_agent_telemetry_trace_badges_and_relation_graph():
    response = agent_result()
    response["evidence"] = [{**EVIDENCE, "source_kind": "api_response"}]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response) as ask:
        page = observed(JOB).run()
        page.text_input[1].set_value("打包配置是什么时候迁移的？")
        next(button for button in page.button if button.label == "查询").click().run()
        assert not page.exception
        ask.assert_called_once_with(
            JOB["dataset_id"], "打包配置是什么时候迁移的？", "search",
            answer_mode="kg_agent",
        )
        metrics = {item.label: item.value for item in page.metric}
        assert metrics["当前模式"] == "智能图谱查证"
        assert metrics["总耗时"] == "12.3 秒"
        assert metrics["查证步数"] == "3 步"
        assert metrics["Neo4j 关系路径"] == "1 条"
        assert metrics["逐字校验引文"] == "1 条"
        assert metrics["新增模型调用"] == "3 次"
        labels = [item.label for item in page.expander]
        assert any("查证轨迹（图谱导航过程）· 3 步 / 2 轮工具" in label for label in labels)
        assert any("展开证据 1 · [官方API]" in label for label in labels)
        rendered = "\n".join(item.value for item in page.markdown)
        assert "先查打包配置迁移的 PR 与文件变化" in rendered
        assert "`搜图谱目录`" in rendered and "`search_graph`" in rendered
        assert "`核验 Git 版本与补丁`" in rendered and "`check_git_evidence`" in rendered
        assert "`精读完整原文`" in rendered and "`read_source`" in rendered
        assert any("Neo4j 路径 1 条 · 新增冻结原文 3 段" in item.value
                   for item in page.caption)
        assert any(item.value == "Neo4j 关系路径图" for item in page.subheader)
        assert any("#326" in item.value and "合并为" in item.value
                   for item in page.markdown)


def test_evidence_only_shows_zero_model_calls_and_lookup_evidence():
    response = result(claims=[])
    response["query"]["filters"] = {"answer_mode": "evidence_only"}
    response["usage"] = {"new_requests": 99, "actual_requests": 99}
    response["lookup_evidence_ids"] = [EVIDENCE["evidence_id"]]
    response["evidence"] = [{**EVIDENCE, "source_kind": "issue_body"}]
    response["gaps"] = [{
        "reason": "external_project", "count": 1,
        "message": "冻结数据集自身的历史覆盖缺口",
    }]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response) as ask:
        page = observed(JOB).run()
        page.radio[0].set_value("evidence_only").run()
        page.text_input[1].set_value("PR #250 最后合并了吗？")
        next(button for button in page.button if button.label == "查询").click().run()
        assert not page.exception
        ask.assert_called_once_with(
            JOB["dataset_id"], "PR #250 最后合并了吗？", "search",
            answer_mode="evidence_only",
        )
        metrics = {item.label: (item.value, item.delta) for item in page.metric}
        assert metrics["当前模式"][0] == "只查证据（可离线）"
        assert metrics["新增模型调用"] == ("0 次模型调用", "离线严格零调用")
        assert any("0 次模型调用" in item.value for item in page.caption)
        assert any("[文本声称]" in item.label for item in page.expander)
        assert any(item.value == EVIDENCE["quote"] for item in page.code)
        assert not any("超出冻结仓库范围" in item.value for item in page.warning)


def test_git_checks_render_each_release_check_and_line_patch():
    patch_text = (
        "diff --git a/setup.cfg b/setup.cfg\n"
        "deleted file mode 100644\n"
        "--- a/setup.cfg\n"
        "+++ /dev/null\n"
        "@@ -1,2 +0,0 @@\n"
        "-[metadata]\n"
        "-name = itsdangerous\n"
    )
    git_evidence = {
        **EVIDENCE, "evidence_id": "git-patch", "source_id": "git-source",
        "quote": patch_text, "end": len(patch_text), "source_kind": "git_output",
        "url": "https://github.com/pallets/itsdangerous/commit/6ebe1aca",
    }
    response = result()
    response["query"]["question"] = "PR #326 删了哪些配置？"
    response["query"]["filters"] = {"answer_mode": "fast"}
    response["claims"] = []
    response["evidence"] = [git_evidence]
    response["paths"] = []
    response["git_checks"] = [{
        "evidence_id": "git-patch",
        "summary": "最早正式版：2.2.0\n删除 setup.cfg 与 setup.py，新增 pyproject.toml",
    }]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response):
        page = observed(JOB).run()
        page.radio[0].set_value("fast").run()
        page.text_input[1].set_value("PR #326 删了哪些配置？")
        next(button for button in page.button if button.label == "查询").click().run()
        assert not page.exception
        assert any("候选提交的 Git 核验（1 项）" == item.label for item in page.expander)
        assert any("逐行补丁 / 正式版核验原文" in item.label for item in page.expander)
        assert any(item.value == patch_text.rstrip("\n") for item in page.code)
        rendered = "\n".join(item.value for item in page.markdown)
        assert "核验 01" in rendered and "Git实证" in rendered
        assert any("最早正式版：2.2.0" in item.value for item in page.caption)


def test_external_project_refusal_is_explicit_and_not_guessed():
    response = result("unsupported", claims=[])
    response["gaps"] = [{
        "reason": "external_project",
        "message": "问题引用仓库外对象",
        "references": ["https://github.com/pallets/flask/pull/5000"],
    }]
    with patch("app.backend.get", return_value=JOB), \
         patch("app.backend.ask", return_value=response):
        page = observed(JOB).run()
        page.text_input[1].set_value("看看 Flask 这个 PR")
        next(button for button in page.button if button.label == "查询").click().run()
        assert not page.exception
        warnings = "\n".join(item.value for item in page.warning)
        assert "超出冻结仓库范围" in warnings
        assert "只覆盖 pallets/itsdangerous" in warnings
        assert not any("合成结论" in item.value for item in page.markdown)
        metrics = {item.label: item.value for item in page.metric}
        assert metrics["新增模型调用"] == "0 次"


def test_evidence_level_mapping_uses_source_and_relation_strength():
    from app.visuals import (
        RELATION_LEVELS,
        evidence_badge_text,
        evidence_card_label,
        evidence_levels,
        relation_evidence_levels,
        source_ref_label,
    )

    paths = [{"relations": [
        {"type": "Defines", "evidence_ids": ["ast"]},
        {"type": "Touches", "evidence_ids": ["ast"]},
    ]}]
    levels = relation_evidence_levels(paths)
    assert levels["ast"] == {"AST静态", "Git实证"}
    item = {"evidence_id": "ast", "source_kind": "code", "quote": "def f(): ..."}
    assert evidence_levels(item, levels) == ("Git实证", "AST静态")
    assert evidence_badge_text(item, levels) == "[Git实证] [AST静态]"
    assert RELATION_LEVELS["ABOUT"] == "LLM抽取"
    assert source_ref_label({
        "url": "https://api.github.com/repos/pallets/itsdangerous/pulls/250"
    }) == "PR #250"
    assert evidence_card_label({
        "url": "https://api.github.com/repos/pallets/itsdangerous/pulls/250",
        "source_kind": "api_response",
    }) == "PR #250 · 官方 API 响应"


def test_query_expansion_caption_and_inferred_evidence_path_focus(tmp_path, monkeypatch):
    manifest = {
        "dataset_id": JOB["dataset_id"],
        "repo": JOB["repo"],
        "profile_version": "full_history_v1",
        "sources": ["one"],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv("HISTORYKG_DEMO_DATASET_DIR", str(tmp_path))
    monkeypatch.delenv("HISTORYKG_REPLAY_FILE", raising=False)

    online_value = result()
    online_value["query_expansion"] = {
        "status": "ok",
        "intent": "change",
        "terms": ["datetime", "timezone", "aware"],
        "code_symbols": ["TimedSerializer.loads"],
        "elapsed_ms": 620.0,
    }
    online_value["timings_ms"] = {
        "retrieve_graph": 410.0,
        "expand_ms": 620.0,
        "answer_ms": 2100.0,
        "total": 3130.0,
    }
    with patch("app.backend.ask", return_value=online_value):
        page = AppTest.from_file(APP).run()
        page.text_input[0].set_value("把日期时间改成带时区合并了吗？")
        page.button[0].click().run()
        assert not page.exception
        captions = [c.value for c in page.caption]
        assert any(
            "意图：改动与合并核查" in c
            and "datetime、timezone、aware" in c
            and "TimedSerializer.loads" in c
            for c in captions
        )
        assert any("前置理解 620 ms" in c for c in captions)

    # Numberless evidence mode uses focus_seed_ids to keep only the focused PR path.
    ev_value = result(claims=[])
    ev_value["query"]["question"] = "早年提议支持永不过期，最后合并了吗？"
    ev_value["query"]["filters"] = {"answer_mode": "evidence_only"}
    ev_value["lookup_evidence_ids"] = [EVIDENCE["evidence_id"]]
    ev_value["focus_seed_ids"] = ["p39"]
    ev_value["paths"] = [
        {
            "entity_ids": ["p39", "d39"],
            "relation_ids": ["r39"],
            "entities": [
                {"id": "p39", "type": "PullRequest", "properties": {"number": 39}},
                {"id": "d39", "type": "Developer", "properties": {}},
            ],
            "relations": [{
                "id": "r39", "from_id": "d39", "to_id": "p39",
                "type": "Authored", "evidence_ids": [],
            }],
        },
        {
            "entity_ids": ["f1", "fn1"],
            "relation_ids": ["rf1"],
            "entities": [
                {"id": "f1", "type": "File", "properties": {"path": "old.py"}},
                {"id": "fn1", "type": "Function", "properties": {"name": "helper"}},
            ],
            "relations": [{
                "id": "rf1", "from_id": "f1", "to_id": "fn1",
                "type": "Defines", "evidence_ids": [],
            }],
        },
    ]
    with patch("app.backend.ask", return_value=ev_value):
        page = AppTest.from_file(APP).run()
        page.radio[0].set_value("evidence_only").run()
        page.text_input[0].set_value("早年提议支持永不过期，最后合并了吗？")
        page.button[0].click().run()
        assert not page.exception
        rendered = "\n".join(item.value for item in page.markdown)
        assert "#39" in rendered
        assert "helper" not in rendered
