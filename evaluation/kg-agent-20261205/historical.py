"""Extract score and comparable metrics from archived runs without invoking models."""

from statistics import median

from lock_inputs import ARCHIVE, BLINKER_ARCHIVE
from run_stage2 import HERE, read


def tokens(usages):
    counts = [u["prompt_tokens"] + u["completion_tokens"] for u in usages
              if u and "prompt_tokens" in u and "completion_tokens" in u]
    return sum(counts) if len(counts) == len(usages) else None


def historical():
    same = ARCHIVE / "同资料补测"
    score_a = read(same / "判分摘要.json")
    calls_a = read(same / "HistoryKG" / "运行汇总.json")["results"]
    calls_codex = read(same / "Codex" / "运行汇总.json")["results"]
    for arm, label in (("A", "纯文本 A"), ("B", "单轮图谱 B"), ("Codex", "本地 Codex")):
        a = score_a["arms"][arm]
        if arm == "Codex":
            total = sum(r["usage"]["input_tokens"] + r["usage"]["output_tokens"] for r in calls_codex)
            citations, charge = None, None
        else:
            total = tokens([r["usage"] for r in calls_a[arm]])
            citations, charge = a["validated_claim_citations"], a["bailian_booked_cny"]
        yield dict(group="A", label=label, score=a["points"], maximum=13,
                   median_s=a["median_seconds"], tokens=total, cny=charge,
                   valid_citations=citations, checked_citations=citations,
                   note="历史 A/B 记录的是已校验的结论引文。Codex token 含缓存输入。")

    receipts = ARCHIVE / "本机彩排"
    for group, name, grades, cost in (
        ("B", "v12.2-新盲测首答回执.json", (7.5, 4), 0.046632),
        ("C", "v12.2-第二套盲测首答回执.json", (6, 2), 0.057602),
    ):
        old = read(receipts / name)
        first = old["first_pass"]
        parts = []
        for i, label in enumerate(("在线", "只查证据")):
            rows = first[:4] if i == 0 else first[4:]
            if group == "B":
                valid = sum(r["evidence_char_offsets_verified"] for r in rows)
                checked = sum(r["evidence_count"] for r in rows)
            else:
                valid = sum(r["evidence_offsets_ok"] for r in rows)
                checked = valid + sum(r["evidence_offsets_bad"] for r in rows)
            parts.append(dict(group=group, label=f"v12.2 {label}", score=grades[i],
                       maximum=(11, 4)[i], median_s=median(r["wall_ms"] for r in rows)/1000,
                       tokens=tokens([r["usage"] for r in rows]) if i == 0 else 0,
                       cny=cost if i == 0 else 0,
                       valid_citations=valid, checked_citations=checked,
                       note="第一套按浏览器耗时，第二套按应用后端耗时。"))
        yield from parts
        yield dict(group=group, label="v12.2 合计", score=sum(grades), maximum=15,
                   median_s=median(r["wall_ms"] for r in first)/1000,
                   tokens=parts[0]["tokens"], cny=cost,
                   valid_citations=sum(r["valid_citations"] for r in parts),
                   checked_citations=sum(r["checked_citations"] for r in parts),
                   note="合并在线与离线的端到端耗时中位数。")

    d_dir = ARCHIVE / "同资料盲测-v12.3"
    d = read(d_dir / "逐题评分与汇总.json")
    d_runs = read(d_dir / "运行回执.json")["results"]
    for arm, label in (("A", "单轮纯文本 A"), ("B", "单轮图谱 B")):
        citations = sum(r["results"][arm]["cited_fragments"] for r in d["pointwise_results"])
        yield dict(group="D", label=label, score=d["totals"][arm], maximum=d["totals"]["max"],
                   median_s=d["totals"][f"median_s_{arm}"], tokens=tokens([r[arm]["usage"] for r in d_runs]),
                   cny=d["provider_cost_cny"][arm], valid_citations=citations, checked_citations=citations,
                   note=f'引用数为逐题评分所引片段。费用不含历史共享前置理解 {d["provider_cost_cny"]["shared"]:.6f} 元。')

    bl = read(HERE.parent / "itsdangerous-v2-20261126" / "blinker-generalization.json")
    for arm, label in (("A_v2", "历史纯文本 A"), ("B_v2_fast", "历史单轮图谱 B")):
        history = bl["qa_results"][arm]
        captures = [read(path) for path in sorted(BLINKER_ARCHIVE.glob(f"{arm}-BL?.json"))]
        uncached = [r for item, r in zip(history["per_question"], captures, strict=True)
                    if not item["answer_cache_hit"]]
        charge = sum((r.get("usage") or {}).get("new_charge_upper_cny", 0) for r in uncached)
        yield dict(group="E", label=label, score=history["score"], maximum=history["max"],
                   median_s=history["median_seconds"], tokens=tokens([r["usage"] for r in captures]),
                   cny=charge, valid_citations=history["total_citations"],
                   checked_citations=history["total_citations"],
                   note=f'仅 BL1–BL6。未命中答案缓存 {len(uncached)} 题，中位 '
                        f'{history["median_seconds_without_answer_cache"]:.3f} 秒。')


if __name__ == "__main__":
    import json
    print(json.dumps(list(historical()), ensure_ascii=False, indent=2))
