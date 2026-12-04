"""Build the 12-slide HistoryKG final defense deck and split high-legibility slide charts.

Supports desensitized public mode (default) and local-only real-name mode (`--realname --roster`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from PIL import Image as PILImage
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
V2_DIR = ROOT / "evaluation/itsdangerous-v2-20261126"
REPORT_FIG_DIR = ROOT / "reports/figures"
SLIDE_FIG_DIR = Path(__file__).resolve().parent / "figures"
FONT_PATH = "/System/Library/Fonts/STHeiti Medium.ttc"
DECK_FONT = "Microsoft YaHei"

# 1280 x 720 px canvas -> 13.3333 x 7.5 in (1 px = 1/96 in, fontSize px * 0.75 = pt)
PX = 1.0 / 96.0


def px(v: float):
    return Inches(v * PX)


def pt_from_px(v: float):
    return Pt(v * 0.75)


def rgb(hex_str: str) -> RGBColor:
    h = hex_str.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


C = {
    "paper": "#F6F8F6",
    "white": "#FFFFFF",
    "ink": "#0F172A",
    "muted": "#475569",
    "green": "#15674F",
    "blue": "#1D4ED8",
    "red": "#B91C1C",
    "pale": "#E6F4EE",
    "dark": "#0C3930",
    "card_dark": "#124E42",
    "card_dark_border": "#2D7A68",
    "soft": "#A7F3D0",
    "border": "#CBD5E1",
}

TEAM_ROLES = [
    ("P1 数据与集成", "URL 作业与范围计划（来源冻结 / 公共契约 / 联调）"),
    ("P2 图谱与查询", "Neo4j 导入与检索（关系路径 / QueryResult / 出处）"),
    ("P3 代码与演化", "Git / AST 静态分析（提交、文件、函数与版本关系）"),
    ("P4 方案、采集与模型（现场主讲）", "前期调研 / 架构 / 独立原型（采集器 / 抽取 / 统一回答器）"),
    ("P5 原型与展示", "Streamlit 页面（状态、证据展示与课程汇报）"),
    ("P6 参考与实验", "独立参考与评审（测试隔离 / A-B 评测 / 统计）"),
]


def setup_matplotlib_fonts() -> None:
    if Path(FONT_PATH).exists():
        font_manager.fontManager.addfont(FONT_PATH)
        prop = font_manager.FontProperties(fname=FONT_PATH)
        plt.rcParams["font.sans-serif"] = [
            prop.get_name(),
            "PingFang SC",
            "Heiti TC",
            "DejaVu Sans",
        ]
    else:
        plt.rcParams["font.sans-serif"] = [
            "PingFang SC",
            "STHeiti",
            "Arial Unicode MS",
            "DejaVu Sans",
        ]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.facecolor"] = "white"
    plt.rcParams["axes.facecolor"] = "#FAFBFD"
    plt.rcParams["axes.edgecolor"] = "#CBD5E1"
    plt.rcParams["axes.linewidth"] = 1.0


def load_v2_data() -> dict:
    names = {
        "scaling": "scaling-benchmark.json",
        "incremental": "incremental-summary.json",
        "extraction": "extraction-v2-summary.json",
        "pareto": "qa-pareto-summary.json",
        "unseen": "qa-unseen-summary.json",
        "blinker": "blinker-generalization.json",
    }
    return {
        k: json.loads((V2_DIR / fname).read_text(encoding="utf-8")) for k, fname in names.items()
    }


def generate_split_slide_figures(data: dict) -> None:
    """Create dedicated high-legibility charts for Slide 6 (Pareto) and Slide 8 (Scaling+Inc)."""
    SLIDE_FIG_DIR.mkdir(parents=True, exist_ok=True)
    setup_matplotlib_fonts()

    # 1) Slide 6: Wide single-panel Latency-Accuracy Pareto Frontier & Codex E Dual-Scope
    pareto = data["pareto"]
    fb = pareto["frozen_baselines"]
    vp = pareto["v2_pareto_arms"]
    e_valid = pareto["codex_e_audit"]["valid_prose_4"]
    e_all = pareto["codex_e_audit"]["all_6"]

    def pct(arm: dict) -> float:
        return arm["score"] / arm["max"] * 100.0

    fig, ax = plt.subplots(figsize=(12.4, 4.35), dpi=240)
    points = [
        ("O 纯大模型", fb["O"]["median_seconds"], pct(fb["O"]), "#94A3B8", "o", (16, -2)),
        ("A_v1 纯文本 RAG", fb["A"]["median_seconds"], pct(fb["A"]), "#64748B", "s", (16, -4)),
        ("B_v1 深度思考", fb["B"]["median_seconds"], pct(fb["B"]), "#0284C7", "o", (14, -22)),
        ("C 双检索基线", fb["C"]["median_seconds"], pct(fb["C"]), "#6366F1", "^", (-118, -14)),
        ("D 双证据极重推理", fb["D"]["median_seconds"], pct(fb["D"]), "#4338CA", "D", (-140, 12)),
        ("Codex E（全部 6 题）", fb["E"]["median_seconds"], pct(e_all), "#F97316", "X", (-145, -8)),
        (
            "Codex E（有效 4 题）",
            e_valid["median_seconds"],
            pct(e_valid),
            "#EA580C",
            "P",
            (-148, -32),
        ),
        (
            "B_v2_low 低思考",
            vp["B_v2_fast_low"]["median_seconds"],
            pct(vp["B_v2_fast_low"]),
            "#059669",
            "s",
            (14, 8),
        ),
        (
            "B_v2_fast_nothink（默认最优）",
            vp["B_v2_fast_nothink"]["median_seconds"],
            pct(vp["B_v2_fast_nothink"]),
            "#DC2626",
            "*",
            (-12, -40),
        ),
    ]
    for name, lat, acc, col, marker, offset in points:
        sz = 340 if marker == "*" else 115
        lat_str = f"{lat:.2f}s" if lat < 10 else f"{lat:.1f}s"
        ax.scatter(
            [lat],
            [acc],
            color=col,
            marker=marker,
            s=sz,
            zorder=5,
            edgecolors="white",
            linewidth=1.1,
        )
        is_best = "B_v2_fast_nothink" in name
        ax.annotate(
            f"{name}\n({acc:.1f}%, {lat_str})",
            xy=(lat, acc),
            xytext=offset,
            textcoords="offset points",
            fontsize=10.0 if is_best else 9.3,
            fontweight="bold" if is_best else "normal",
            color="#991B1B" if is_best else "#0F172A",
            arrowprops=dict(arrowstyle="-", lw=0.9, color="#94A3B8"),
            bbox=dict(
                boxstyle="round,pad=0.22",
                fc="#FEF2F2" if is_best else "white",
                ec="#FCA5A5" if is_best else "#E2E8F0",
                alpha=0.92,
            ),
        )

    p_x = [
        vp["B_v2_fast_nothink"]["median_seconds"],
        vp["B_v2_fast_low"]["median_seconds"],
        fb["D"]["median_seconds"],
    ]
    ax.plot(
        p_x,
        [100.0, 100.0, 100.0],
        linestyle="--",
        color="#DC2626",
        linewidth=1.8,
        alpha=0.7,
        label="100% 准确率 Pareto 前沿（公共 6 题，满分 17）",
    )
    ax.set_xscale("log")
    ax.set_xlim(1.8, 460)
    ax.set_ylim(0, 118)
    ax.set_xlabel("单题中位延迟（秒，对数坐标）", fontsize=11.5, fontweight="bold", color="#1E293B")
    ax.set_ylabel("公共 6 题准确率 (%)", fontsize=11.5, fontweight="bold", color="#1E293B")
    ax.set_title(
        "延迟—准确率 Pareto 前沿与通用 Agent（Codex CLI E 组）双口径对照",
        fontsize=13.2,
        fontweight="bold",
        color="#0F172A",
        pad=10,
    )
    ax.tick_params(labelsize=10.2)
    ax.grid(True, which="both", linestyle="--", alpha=0.35)
    ax.legend(loc="lower right", fontsize=10.0, frameon=True)
    plt.tight_layout()
    fig.savefig(SLIDE_FIG_DIR / "slide6_pareto.png", dpi=240, bbox_inches="tight", pad_inches=0.16)
    plt.close(fig)

    # 2) Slide 8: Crisp 2-panel Scaling (1x/5x/10x) + Neo4j Incremental (T1->T2->T3)
    sc = data["scaling"]["scales"]
    inc = data["incremental"]["stages"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.0, 4.55), dpi=240)

    labels = ["1x\n(4.1k / 11.7k)", "5x\n(20.3k / 58.4k)", "10x\n(40.7k / 116.7k)"]
    snap_p50 = [sc[k]["snapshot"]["overall_p50_ms"] / 1000.0 for k in ("1x", "5x", "10x")]
    cyp_p50 = [sc[k]["cypher_subgraph"]["overall_p50_ms"] / 1000.0 for k in ("1x", "5x", "10x")]
    x = [0, 1, 2]
    ax1.plot(x, snap_p50, "-o", color="#DC2626", lw=2.6, ms=8.5, label="全量 snapshot")
    ax1.plot(x, cyp_p50, "-s", color="#1D4ED8", lw=2.6, ms=8.5, label="按需 cypher_subgraph")
    for i, (sv, cv, k) in enumerate(zip(snap_p50, cyp_p50, ("1x", "5x", "10x"), strict=True)):
        if i == 1:
            ax1.annotate(
                f"{sv:.2f}s",
                xy=(i, sv),
                xytext=(-12, 8),
                textcoords="offset points",
                ha="right",
                va="bottom",
                fontsize=10.2,
                color="#991B1B",
                fontweight="bold",
            )
        else:
            ax1.text(
                i,
                sv + 1.1,
                f"{sv:.2f}s",
                ha="center",
                fontsize=10.2,
                color="#991B1B",
                fontweight="bold",
            )
        if i == 0:
            ax1.text(
                0.08,
                cv - 0.9,
                f"{cv:.2f}s ({sc[k]['speedup_p50']:.2f}x)",
                ha="left",
                va="top",
                fontsize=9.8,
                color="#1E40AF",
                fontweight="bold",
            )
        else:
            ax1.text(
                i,
                cv + 1.0,
                f"{cv:.2f}s ({sc[k]['speedup_p50']:.2f}x)",
                ha="center",
                fontsize=9.8,
                color="#1E40AF",
                fontweight="bold",
            )
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=10.2)
    ax1.set_xlim(-0.32, 2.38)
    ax1.set_ylim(-2.6, max(snap_p50) * 1.18)
    ax1.set_ylabel("检索 P50 延迟（秒）", fontsize=11.0, fontweight="bold", color="#1E293B")
    ax1.set_title("A. 同一冻结图谱的 1x–10x 克隆压测", fontsize=12.5, fontweight="bold", pad=10)
    ax1.tick_params(labelsize=10.0)
    ax1.grid(True, linestyle="--", alpha=0.45)
    ax1.legend(loc="upper left", fontsize=10.0, frameon=True)

    t_labels = ["T1 初始\n(≤2018-10)", "T2 增量\n(≤2021-05)", "T3 增量\n(全历史)"]
    ents = [inc["T1_initial"]["entities"], inc["T2_delta"]["entities"], inc["T3_delta"]["entities"]]
    rels = [
        inc["T1_initial"]["relations"],
        inc["T2_delta"]["relations"],
        inc["T3_delta"]["relations"],
    ]
    bx = [0, 1, 2]
    ax2.bar([i - 0.18 for i in bx], ents, 0.34, label="实体数", color="#0EA5E9")
    ax2.bar([i + 0.18 for i in bx], rels, 0.34, label="关系数", color="#6366F1")
    for i, (e, r) in enumerate(zip(ents, rels, strict=True)):
        ax2.text(i - 0.18, e + 260, f"{e:,}", ha="center", fontsize=9.8, fontweight="bold")
        ax2.text(i + 0.18, r + 260, f"{r:,}", ha="center", fontsize=9.8, fontweight="bold")
    ax2.set_xticks(bx)
    ax2.set_xticklabels(t_labels, fontsize=10.2)
    ax2.set_ylim(0, max(rels) * 1.24)
    ax2.set_ylabel("图谱对象数", fontsize=11.0, fontweight="bold", color="#1E293B")
    ax2.set_title("B. T1 → T2 → T3 Neo4j 存储层增量写入", fontsize=12.5, fontweight="bold", pad=10)
    ax2.tick_params(labelsize=10.0)
    ax2.grid(axis="y", linestyle="--", alpha=0.45)
    ax2.legend(loc="upper left", fontsize=10.0, frameon=True)
    t3d = inc["T3_delta"]["delta_ms"] / 1000.0
    t3f = inc["T3_delta"]["full_rebuild_ms"] / 1000.0
    ax2.text(
        0.52,
        0.79,
        f"T3 apply_delta = {t3d:.2f}s vs 全量重建 = {t3f:.2f}s\n"
        f"写入比值 {inc['T3_delta']['speedup_vs_full_rebuild']}x · 图指纹 100% 一致",
        transform=ax2.transAxes,
        ha="center",
        fontsize=9.6,
        fontweight="bold",
        color="#1E3A8A",
        bbox=dict(boxstyle="round,pad=0.35", fc="#EFF6FF", ec="#3B82F6", lw=1.2),
    )

    plt.tight_layout(w_pad=2.8)
    fig.savefig(
        SLIDE_FIG_DIR / "slide8_scaling_incremental.png",
        dpi=240,
        bbox_inches="tight",
        pad_inches=0.16,
    )
    plt.close(fig)


def set_slide_bg(slide, hex_color: str) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = rgb(hex_color)


def add_box(
    slide,
    text: str,
    left: float,
    top: float,
    width: float,
    height: float,
    size_px: float,
    *,
    bold: bool = False,
    color: str = C["ink"],
    align: str = "left",
    valign: str = "top",
    line_spacing: float = 1.18,
):
    tb = slide.shapes.add_textbox(px(left), px(top), px(width), px(height))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = px(2)
    tf.margin_right = px(2)
    tf.margin_top = px(1)
    tf.margin_bottom = px(1)
    tf.vertical_anchor = {
        "top": MSO_ANCHOR.TOP,
        "middle": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }[valign]
    align_map = {
        "left": PP_ALIGN.LEFT,
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
    }
    lines = text.split("\n")
    for idx, line in enumerate(lines):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align_map[align]
        p.line_spacing = line_spacing
        run = p.add_run()
        run.text = line
        run.font.name = DECK_FONT
        run.font.size = pt_from_px(size_px)
        run.font.bold = bold
        run.font.color.rgb = rgb(color)
    return tb


def add_card(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    fill_hex: str = C["white"],
    border_hex: str = C["border"],
):
    sh = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, px(left), px(top), px(width), px(height)
    )
    sh.adjustments[0] = 0.04
    sh.fill.solid()
    sh.fill.fore_color.rgb = rgb(fill_hex)
    sh.line.color.rgb = rgb(border_hex)
    sh.line.width = Pt(1.0)
    return sh


def set_cell_border(cell, border_hex: str = "CBD5E1", width_emu: str = "6350") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for edge in ("lnL", "lnR", "lnT", "lnB"):
        for existing in tc_pr.findall(qn(f"a:{edge}")):
            tc_pr.remove(existing)
        ln = OxmlElement(f"a:{edge}")
        ln.set("w", width_emu)
        ln.set("cap", "flat")
        ln.set("cmpd", "sng")
        ln.set("algn", "ctr")
        solid = OxmlElement("a:solidFill")
        srgb = OxmlElement("a:srgbClr")
        srgb.set("val", border_hex.lstrip("#"))
        solid.append(srgb)
        ln.append(solid)
        tc_pr.append(ln)


def add_table(
    slide,
    values: list[list[str]],
    widths: list[float],
    left: float,
    top: float,
    height: float,
    font_size_px: float = 16.0,
    left_align_cols: set[int] | None = None,
):
    rows_n = len(values)
    cols_n = len(widths)
    total_w = sum(widths)
    shape = slide.shapes.add_table(rows_n, cols_n, px(left), px(top), px(total_w), px(height))
    tbl = shape.table
    for c_idx, w in enumerate(widths):
        tbl.columns[c_idx].width = px(w)
    row_h = height / rows_n
    for r_idx in range(rows_n):
        tbl.rows[r_idx].height = px(row_h)

    left_cols = left_align_cols if left_align_cols is not None else {0}
    for r_idx, row in enumerate(values):
        for c_idx, val in enumerate(row):
            cell = tbl.cell(r_idx, c_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(
                C["dark"] if r_idx == 0 else (C["white"] if r_idx % 2 == 1 else C["pale"])
            )
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = px(8)
            cell.margin_right = px(8)
            cell.margin_top = px(3)
            cell.margin_bottom = px(3)
            set_cell_border(cell, "94A3B8" if r_idx == 0 else "CBD5E1")
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = (
                PP_ALIGN.CENTER
                if (r_idx == 0 and c_idx not in {0})
                else (PP_ALIGN.LEFT if c_idx in left_cols else PP_ALIGN.CENTER)
            )
            if r_idx == 0:
                p.alignment = PP_ALIGN.LEFT if c_idx == 0 else PP_ALIGN.CENTER
            run = p.add_run()
            run.text = val
            run.font.name = DECK_FONT
            run.font.size = pt_from_px(font_size_px)
            run.font.bold = r_idx == 0
            run.font.color.rgb = rgb(C["white"] if r_idx == 0 else C["ink"])
    return shape


def add_figure_fit(
    slide, img_path: Path, left: float, top: float, width: float, height: float
) -> None:
    with PILImage.open(img_path) as im:
        iw, ih = im.size
    box_ratio = width / height
    img_ratio = iw / ih
    if img_ratio > box_ratio:
        draw_w = width
        draw_h = width / img_ratio
    else:
        draw_h = height
        draw_w = height * img_ratio
    draw_l = left + (width - draw_w) / 2.0
    draw_t = top + (height - draw_h) / 2.0
    slide.shapes.add_picture(str(img_path), px(draw_l), px(draw_t), px(draw_w), px(draw_h))


def add_page(prs: Presentation, tag: str, title: str | None, notes: str, *, dark: bool = False):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    set_slide_bg(slide, C["dark"] if dark else C["paper"])
    add_box(slide, tag, 64, 30, 960, 28, 17, bold=True, color=C["soft"] if dark else C["green"])
    if title:
        add_box(
            slide,
            title,
            64,
            62,
            1152,
            52,
            32,
            bold=True,
            color=C["white"] if dark else C["ink"],
        )
    add_box(
        slide,
        "HistoryKG v2  ·  复旦《知识图谱》2026秋 · 第九组（选题三）",
        64,
        680,
        860,
        22,
        13,
        color=C["soft"] if dark else C["muted"],
    )
    page_num = f"{len(prs.slides):02d} / 12"
    add_box(
        slide,
        page_num,
        1120,
        680,
        96,
        22,
        13,
        color=C["soft"] if dark else C["muted"],
        align="right",
    )
    slide.notes_slide.notes_text_frame.text = notes
    return slide


def load_realname_roster(roster_path: Path) -> list[dict]:
    raw = json.loads(roster_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw.get("confirmed_for_course_submission"):
        raise ValueError("实名课件生成需要 confirmed_for_course_submission=true 的私有名单。")
    members = raw.get("members") or []
    if len(members) != 6:
        raise ValueError("私有名单须包含 6 位成员。")
    if all(isinstance(m, dict) and m.get("role") for m in members):
        by_role = {str(m["role"]).strip().upper(): m for m in members}
        expected = [f"P{i}" for i in range(1, 7)]
        if all(r in by_role for r in expected):
            return [by_role[r] for r in expected]
    return members


def build_deck(
    output: Path,
    *,
    realname: bool = False,
    roster_path: Path | None = None,
) -> None:
    data = load_v2_data()
    generate_split_slide_figures(data)

    roster = load_realname_roster(roster_path) if (realname and roster_path) else None
    if realname and roster is None:
        raise ValueError("--realname 模式必须同时传入 --roster 路径。")

    blinker = data["blinker"]
    blinker_ents = sum(blinker["entity_counts"].values())
    blinker_rels = sum(blinker["relation_counts"].values())
    blinker_b = blinker["qa_results"]["B_v2_fast"]
    blinker_a = blinker["qa_results"]["A_v2"]
    blinker_b_acc = f"{blinker_b['score'] / blinker_b['max'] * 100:.1f}"
    blinker_a_acc = f"{blinker_a['score'] / blinker_a['max'] * 100:.1f}"

    sc10 = data["scaling"]["scales"]["10x"]
    inc_t3 = data["incremental"]["stages"]["T3_delta"]
    inc_eq_text = (
        "T3 图指纹完全一致" if inc_t3.get("equivalence", {}).get("fingerprint_equal") else "待核对"
    )

    prs = Presentation()
    prs.slide_width = Inches(1280 * PX)
    prs.slide_height = Inches(720 * PX)

    # Slide 1: Cover
    s1 = add_page(
        prs,
        "知识图谱概念与技术  ·  期末项目答辩（v2 增强版）",
        None,
        "开场说明选题三定位：围绕开源项目决策原因、真实代码改动与正式版本归属做可追溯图谱问答。",
        dark=True,
    )
    add_box(
        s1,
        "HistoryKG：\nGitHub 项目考古学家",
        64,
        148,
        1140,
        178,
        60,
        bold=True,
        color=C["white"],
        line_spacing=1.12,
    )
    add_box(
        s1,
        "面向软件演化历史的知识图谱构建、按需子图检索与原文可追溯问答",
        64,
        348,
        1120,
        46,
        24,
        color=C["soft"],
    )
    add_card(s1, 64, 434, 1152, 166, C["card_dark"], C["card_dark_border"])
    add_box(
        s1,
        "• 主验证基线：pallets/itsdangerous（7,417 条冻结来源 · 4,067 实体 · 11,674 关系）\n"
        f"• Blinker 零代码迁移：{blinker_ents:,} 实体、{blinker_rels:,} 关系、"
        f"{blinker['closes_edges']} 条官方 Closes。\n"
        "• 公共 6 题 17/17（中位 3.40 秒）；未见 8 题 20/22；10x 克隆压测检索 P50 提速 7.80 倍。",
        88,
        456,
        1104,
        126,
        18,
        color=C["white"],
        line_spacing=1.35,
    )
    p4_info = f"主讲人：{roster[3]['name']} · {roster[3]['student_id']}" if roster else (
        "成员姓名学号详见第 11 页及课程实名提交版"
    )
    add_box(
        s1,
        f"汇报组别：第九组（{p4_info}）    2026 年 12 月",
        64,
        626,
        1140,
        30,
        16,
        color=C["soft"],
    )

    # Slide 2: Motivation & Challenges
    s2 = add_page(
        prs,
        "01  问题定义与研究动机",
        "为什么纯大模型与分块 RAG 在“项目考古”上容易失真？",
        "强调三种信息不对称：ClaimsToClose 不等于 Closes；merge_commit_sha 不等于真正合并；"
        "分支 tag 不等于官方 Release。",
    )
    col_w = 364
    cols = [
        (
            "1. 纯文本 RAG 缺多跳关系链",
            "Issue 讨论、PR 正文、Git 提交与正式版清单分散在不同源头。\n\n"
            "纯向量/BM25 检不到关联文件的完整 Diff，在未见题 U2 与 Blinker BL2 上直接得 0 分。",
            "→ 需显式 Issue–PR–Commit–File 图谱",
            C["blue"],
        ),
        (
            "2. 通用编码 Agent 太慢太贵",
            "直接让 Codex CLI 等 Agent 现场遍历源码与网页虽可读出事实，但每题耗时 202s–369s、"
            "吞吐 150 万–443 万 Tokens。\n\n无法支撑课堂现场秒级自由追问。",
            "→ 需预构建冻结图谱 + 按需子图",
            C["red"],
        ),
        (
            "3. 工程证据存在强弱陷阱",
            "文本写 Closes #146 仅是声称（ClaimsToClose），未必真关闭；未合并 PR 也有 "
            "merge_commit_sha；Bot 升级常被误当架构决策。\n\n"
            "必须显式区分五级可信度并用 PROMPT_V2 过滤自动化噪声。",
            "→ 逐字偏移锚定，拒绝零依据编造",
            C["green"],
        ),
    ]
    for idx, (ctitle, cbody, cfoot, ccol) in enumerate(cols):
        x = 64 + idx * (col_w + 30)
        add_card(s2, x, 146, col_w, 434, C["white"], C["border"])
        add_box(s2, ctitle, x + 22, 168, col_w - 44, 52, 21, bold=True, color=ccol)
        add_box(s2, cbody, x + 22, 236, col_w - 44, 254, 16.5, color=C["ink"], line_spacing=1.32)
        add_box(s2, cfoot, x + 22, 518, col_w - 44, 44, 15.5, bold=True, color=ccol)
    add_box(
        s2,
        "核心目标：在完全离线冻结、零目标仓代码执行前提下，实现“可解释、能抗追问、秒级响应、跨仓复用”的软件历史知识图谱。",
        64,
        604,
        1152,
        48,
        18.5,
        bold=True,
        color=C["dark"],
    )

    # Slide 3: Architecture
    s3 = add_page(
        prs,
        "02  系统总体架构（v2 升级主线）",
        "从离线静态冻结采集到 Cypher 秒级可追溯问答",
        "对应报告第 4 节。核心四大改进：GraphQL 只读 Closes、Neo4j 分批事务 + Cypher 按需子图、"
        "PROMPT_V2 去噪、reasoning_effort=none。",
    )
    add_figure_fit(s3, REPORT_FIG_DIR / "fig1_architecture.png", 64, 128, 1152, 470)
    add_box(
        s3,
        "安全铁律：仅静态读取 Git 裸仓与 Python AST（零目标代码执行）；"
        "仅允许只读 GitHub GET 与无 mutation GraphQL 查询。",
        64,
        612,
        1152,
        44,
        17,
        bold=True,
        color=C["green"],
    )

    # Slide 4: Schema & 5-tier provenance
    s4 = add_page(
        prs,
        "03  图谱本体 Schema 与五级可信度体系",
        "9 类工程实体、14 类有向关系与字符偏移校验",
        "展示严格区分的五级可信度徽章，避免把文本声称与 LLM 抽取当成官方或 Git 实证。",
    )
    add_figure_fit(s4, REPORT_FIG_DIR / "fig2_schema_and_evidence_chain.png", 64, 128, 1152, 468)
    add_box(
        s4,
        "按 Unicode 字符偏移核对引文与冻结原文。论断能否由引文支持，结合评分项与上下文独立核查。",
        64,
        610,
        1152,
        44,
        17,
        bold=True,
        color=C["dark"],
    )

    # Slide 5: Extraction v1 vs v2
    s5 = add_page(
        prs,
        "04  真实知识抽取实验：Prompt v1 → v2",
        "抽取精确率提高，未见集的召回出现取舍",
        "端到端保留运行失败。成功覆盖条件只比较两版都经过模型处理且全部块成功的同一批讨论。"
        "heldout20 有一个未决参考，条件得分基于已解析参考。",
    )
    add_figure_fit(s5, REPORT_FIG_DIR / "fig3_extraction_v2.png", 64, 134, 758, 424)
    add_card(s5, 840, 134, 376, 424, C["white"], C["border"])
    add_box(s5, "运行覆盖与共同成功条件", 862, 152, 332, 34, 20, bold=True, color=C["green"])
    add_box(
        s5,
        "orig30 覆盖 28/30 → 27/30\n"
        "失败块 1 → 2，同一空单元无模型块\n"
        "heldout20 覆盖 18/20 → 20/20\n"
        "失败块 2 → 0\n\n"
        "两版都成功的 orig30（26 个）\n"
        "精确率 28.6% → 66.7%\n"
        "召回 54.5% → 90.9%\n\n"
        "两版都成功的 heldout20（18 个）\n"
        "精确率 52.9% → 72.7%\n"
        "召回 81.8% → 72.7%",
        862,
        198,
        334,
        344,
        16.5,
        color=C["ink"],
        line_spacing=1.24,
    )
    add_box(
        s5,
        "左图计入运行失败。heldout20 有 1 条未决参考，两套计分均只展示基于已解析参考的条件比率。\n"
        "精确率区间仍有重叠。端到端命中数相同，但两版命中的具体决定不同。",
        64,
        578,
        1152,
        74,
        15.5,
        color=C["muted"],
        line_spacing=1.28,
    )

    # Slide 6: Pareto & Codex E (DEDICATED SPLIT SINGLE-PANEL CHART!)
    s6 = add_page(
        prs,
        "05  问答对比与 Codex E 双口径审计",
        "图谱快问在公共 6 题得 17/17，中位 3.40 秒",
        "比较 Codex 全部 6 题与有效正文的 4 题。相同 4 题上图谱快问得 11/11，中位 3.40 秒。"
        "271 条为图路径挂载证据与回答引文合集（含 22 条独立论断引文），均逐字匹配原文。",
    )
    add_figure_fit(s6, SLIDE_FIG_DIR / "slide6_pareto.png", 64, 122, 1152, 376)
    add_table(
        s6,
        [
            ["方法组", "全部6题(17分)", "有效4题(11分)", "中位延迟", "资源与回执证据特点"],
            ["A_v1 纯文本 RAG", "9.5 (55.9%)", "6.5 (59.1%)", "25.2s", "缺多跳链与 Diff 来源"],
            ["D 双证据极重推理", "17.0 (100%)", "11.0 (100%)", "154.6s", "准确率天花板但耗时过长"],
            [
                "Codex E 通用 Agent",
                "10.5 (61.8%)",
                "10.5 (95.5%)",
                "230s / 263s",
                "Q1/Q5封装报错；耗150万–443万Tok",
            ],
            [
                "B_v2_fast_nothink",
                "17.0 (100%)",
                "11.0 (100%)",
                "3.40s",
                "271条证据100%匹配（含22条论断引文）",
            ],
        ],
        [238, 162, 162, 168, 422],
        64,
        506,
        152,
        13.5,
        left_align_cols={0, 4},
    )

    # Slide 7: Sealed Unseen 8Q
    s7 = add_page(
        prs,
        "06  未见题评测与答案缓存",
        "未见 8 题中，图谱快问得 20/22，纯文本得 14/22",
        "U5、U8 快问复用先跑的 A_v2 答案，计时单独列出未命中缓存的 6 题中位 3.26s。"
        "U6 失分实为评测期 RELEASE_MEMBERSHIP 路由正则漏匹配“正式 GitHub Release”，"
        "现已在代码中修复并离线回归通过，表内保留历史冻结分。",
    )
    add_table(
        s7,
        [
            [
                "未见题与考察类型",
                "满分",
                "A_v2 纯文本",
                "B_v2_fast 图谱",
                "B_v2_deep",
                "关键胜出原因 / 诚实定位",
            ],
            ["U1 维持 SHA1 决策与双原因", "4", "3.0", "4.0", "4.0", "精准定位维护者两则回复"],
            [
                "U2 拒收加密载荷与替代建议",
                "3",
                "0.0",
                "3.0",
                "3.0",
                "Decision+ABOUT 边避免漏掉核心结论",
            ],
            [
                "U3 PR #377 SHA 与修改文件",
                "3",
                "1.5",
                "3.0",
                "3.0",
                "MergedAs → Commit → Touches 链",
            ],
            ["U4 PR #405 SHA 与修改文件", "3", "2.0", "3.0", "2.5", "深思档多列了旁支文件"],
            [
                "U5 / U7 / U8（发布/源码/假前提）",
                "6",
                "6.0",
                "6.0",
                "6.0",
                "快问 U5、U8 复用已有答案",
            ],
            [
                "U6 PR #373 最早正式版边界",
                "3",
                "1.5",
                "1.0",
                "1.0",
                "路由正则漏匹配“正式 GitHub Release”（已修）",
            ],
            [
                "总分 / 未命中缓存中位耗时",
                "22",
                "14.0 / 2.71s",
                "20.0 / 3.26s",
                "19.5 / 9.66s",
                "未缓存题数：8 / 6 / 8；论断引文 14 vs 20",
            ],
        ],
        [296, 68, 146, 158, 134, 350],
        64,
        142,
        400,
        14.5,
        left_align_cols={0, 5},
    )
    add_box(
        s7,
        "快问含缓存 8 题中位 2.98 秒，排除 U5、U8 后为 3.26 秒；"
        "回执证据合集 370 条（含图路径挂载证据与 20 条独立论断引文）。",
        64,
        566,
        1152,
        74,
        17.5,
        bold=True,
        color=C["green"],
        line_spacing=1.28,
    )

    # Slide 8: Scaling & Incremental Evolution (DEDICATED SPLIT 2-PANEL CHART!)
    s8 = add_page(
        prs,
        "07  受控工程验证",
        "同一图谱克隆压测与 Neo4j 增量写入",
        "10x 使用单一冻结数据的复制品。1.19 倍只计算 Neo4j 写入阶段，"
        "采集、抽取与 SQLite 索引准备均在计时之外。",
    )
    add_figure_fit(s8, SLIDE_FIG_DIR / "slide8_scaling_incremental.png", 64, 128, 1152, 404)
    add_card(s8, 64, 546, 560, 114, C["white"], C["border"])
    ent10 = sc10["counts"]["entities"]
    rel10 = sc10["counts"]["relations"]
    add_box(
        s8,
        f"10x 克隆压测（{ent10:,} 实体 / {rel10:,} 关系）",
        84,
        558,
        520,
        28,
        16.5,
        bold=True,
        color=C["blue"],
    )
    add_box(
        s8,
        f"10x 检索 P50：全图 {sc10['snapshot']['overall_p50_ms'] / 1000:.2f}s，"
        f"按需 {sc10['cypher_subgraph']['overall_p50_ms'] / 1000:.2f}s"
        f"（提速 {sc10['speedup_p50']:.2f} 倍）。真实大型仓库拓扑仍需另测。",
        84,
        592,
        520,
        56,
        14.5,
        line_spacing=1.28,
    )

    add_card(s8, 656, 546, 560, 114, C["white"], C["border"])
    add_box(s8, "T3 存储层增量写入", 676, 558, 520, 28, 16.5, bold=True, color=C["green"])
    add_box(
        s8,
        f"增量 {inc_t3['delta_ms'] / 1000:.2f}s，全量 {inc_t3['full_rebuild_ms'] / 1000:.2f}s"
        f"（比值 {inc_t3['speedup_vs_full_rebuild']:.2f} 倍），{inc_eq_text}。"
        "计时排除采集、抽取与索引准备。",
        676,
        592,
        520,
        56,
        14.5,
        line_spacing=1.28,
    )

    # Slide 9: Second-Repo Generalization (pallets-eco/blinker)
    s9 = add_page(
        prs,
        "08  第二仓库零改造跨仓迁移：pallets-eco/blinker",
        "复用业务代码建图，查回关闭、合并和改动链",
        "BL2 从图里选取已知存在的 Closes、MergedAs、Touches 路径后出题。"
        "BL3 失分同源于评测期 RELEASE_MEMBERSHIP 漏匹配“包含在”"
        "（代码已修复并离线验证），表内保持历史冻结分。",
    )
    b_cards = [
        (
            "端到端构建实体",
            f"{blinker_ents:,}",
            f"含 {blinker['entity_counts']['Function']:,} AST 函数 · "
            f"{blinker['entity_counts']['Commit']} 提交 · "
            f"{blinker['entity_counts']['Decision']} Decision",
            C["ink"],
        ),
        (
            "官方 GraphQL Closes",
            f"{blinker['closes_edges']} 条",
            f"总计 {blinker_rels:,} 条关系 · validation_status={blinker['validation_status']}",
            C["blue"],
        ),
        (
            "迁移验证题 B_v2_fast",
            f"{blinker_b_acc}%",
            f"{blinker_b['score']} / {blinker_b['max']} 分，纯文本 {blinker_a_acc}%",
            C["green"],
        ),
    ]
    for idx, (label, val, sub, col) in enumerate(b_cards):
        x = 64 + idx * 394
        add_card(s9, x, 142, 364, 168, C["white"], C["border"])
        add_box(s9, label, x + 22, 158, 320, 26, 17, bold=True, color=C["muted"])
        add_box(s9, val, x + 22, 192, 320, 58, 42, bold=True, color=col)
        add_box(s9, sub, x + 22, 262, 320, 36, 14.2, color=C["muted"])
    add_table(
        s9,
        [
            ["验证环节 / 题目", "A_v2 纯文本", "B_v2_fast 图谱", "迁移验证内容 / 诚实定位"],
            ["BL1 正式发布时间 UTC", "2 / 2", "2 / 2", "Release API 与时间索引"],
            [
                "BL2 Issue←PR→SHA→File 链",
                "0 / 3（被依赖 PR 干扰）",
                "3 / 3",
                "GraphQL Closes、PR #141、提交 8a6693cf",
            ],
            ["BL4 Signal.connect/send 源码", "2 / 2", "2 / 2", "Python AST 静态解析"],
            ["BL5/BL6 决定依据与假前提", "4 / 4", "4 / 4", "回退理由与证据不足时拒答"],
            ["BL3 跨多版本标签归属", "1 / 2", "1 / 2", "路由正则漏匹配“包含在”（已修并离线验证）"],
        ],
        [292, 224, 212, 424],
        64,
        332,
        276,
        14.5,
        left_align_cols={0, 3},
    )
    add_box(
        s9,
        "部分题目从建成图谱中选取已知事实构造，用于核对零改造迁移与关系链查询；独立出题的泛化表现待另测。",
        64,
        626,
        1152,
        34,
        16,
        color=C["muted"],
    )

    # Slide 10: Live Workbench UI & Dual Fallback
    s10 = add_page(
        prs,
        "09  课堂演示",
        "实时工作台与六题录制回放",
        "实时新提问依赖 Neo4j 和模型通道。回放页面展示已录制的六题，"
        "现场演示主走实时工作台，断网时切离线回放。",
    )
    add_figure_fit(s10, REPORT_FIG_DIR / "fig6_workbench_demo.png", 64, 132, 766, 518)
    add_card(s10, 850, 132, 366, 518, C["white"], C["border"])
    add_box(s10, "演示操作要点", 872, 152, 322, 32, 21, bold=True, color=C["green"])
    add_box(
        s10,
        "1. 极简无干扰界面\n"
        "已隐藏默认 Deploy 按钮，提供快速实证（推荐）/深度思考开关与 4 枚一键场景按钮。\n\n"
        "2. 四项毫秒级透明遥测\n"
        "如左图实测：图谱检索 867ms、生成 3754ms、50 条路径、47 条原文。\n\n"
        "3. 五级强度徽章直连原文\n"
        "MergedAs [官方API] 与 Touches [Git实证] 直接下挂可展开 diff 原文。\n\n"
        "4. 双轨防翻车兜底\n"
        "实时工作台支持老师随机出新题；断网时一键切换 6 题录制回放展示证据链。",
        872,
        196,
        322,
        438,
        15.2,
        color=C["ink"],
        line_spacing=1.26,
    )

    # Slide 11: Honest Limitations & Team Division
    s11 = add_page(
        prs,
        "10  诚实局限、适用边界与团队分工",
        (
            "不夸大指标边界，六位成员实名分工与全员 100 分互评已确认"
            if realname
            else "不夸大指标边界，实名成员信息与互评留空待课程版填报"
        ),
        "提醒答辩时不回避 U6/BL3 路由正则短板（已修复并离线验证，保留历史分数）与 FN 召回上限；"
        "公开版保持匿名，课程实名提交版填报六位成员确认信息。",
    )
    add_card(s11, 64, 128, 552, 188, C["white"], C["border"])
    add_box(s11, "客观局限与已落实改进", 82, 140, 516, 26, 17, bold=True, color=C["red"])
    add_box(
        s11,
        "• 抽取覆盖与召回：共同成功的未见集里，v2 精确率提高但召回小幅回落。\n"
        "• 路由正则边界（U6 / BL3 真实根因）：评测期 RELEASE_MEMBERSHIP 未匹配“正式 GitHub Release”"
        "与“包含在”，误分至 change 分别失 2 分与 1 分；现已修复并补全双意图 diff 检索，"
        "经双仓冻结集离线回归验证（历史冻结分不变）。\n"
        "• 适用边界：专为含演化链与决策争议仓设计，纯静态百科场景收益较低。",
        82,
        170,
        516,
        140,
        13.2,
        line_spacing=1.22,
    )
    add_card(s11, 636, 128, 580, 188, C["white"], C["border"])
    add_box(s11, "统计与隐私诚信承诺", 654, 140, 544, 26, 17, bold=True, color=C["green"])
    privacy_line = (
        "• 本版本为课程实名提交版（六位成员姓名、学号与全员 100 分互评经团队 2026-12-04 确认），"
        "公开仓库保持脱敏占位。"
        if realname
        else "• 公开版保留空白占位：成员姓名、学号与组内互评经团队确认后，"
        "仅放入本地隔离的课程实名提交版。"
    )
    add_box(
        s11,
        "• heldout20 含 1 条未决参考，严格按 reference_complete=False 披露，绝不凑整。\n"
        "• Codex E 兼报全部 6 题（61.8%）与有效 4 题（95.5%）；"
        "证据数明确区分图路径挂载与论断引文。\n" + privacy_line,
        654,
        170,
        544,
        140,
        13.2,
        line_spacing=1.22,
    )
    team_rows = [["组内角色", "成员姓名", "学号", "核心负责模块", "自评/互评"]]
    for idx, (role, scope) in enumerate(TEAM_ROLES):
        if roster:
            name = roster[idx]["name"]
            sid = roster[idx]["student_id"]
            peer = "100 分"
        else:
            name = "待填报"
            sid = "待填报"
            peer = "待组内确认"
        team_rows.append([role, name, sid, scope, peer])
    add_table(
        s11,
        team_rows,
        [278, 98, 134, 530, 112],
        64,
        328,
        336,
        12.8,
        left_align_cols={0, 3},
    )

    # Slide 12: Audience-Facing Closing & Live Demo Q&A Invitation
    s12 = add_page(
        prs,
        "11  总结与现场演示",
        "总结与现场演示邀请",
        "收尾页：概括四项核心实测结果，随后切入实时 Streamlit 工作台演示"
        "（先跑一道预设案例再邀老师随机出题；若现场断网则切 6 题离线回放）。",
        dark=True,
    )
    final_metrics = [
        ("100% / 3.40s", "公共 6 题 Pareto 最优\n（较原版快 12.3x）"),
        ("+27.3pp", "8 道未见题盲测\n图谱相对纯文本增益"),
        ("7.80x", "10x 克隆压测\n按需子图检索提速"),
        ("12 / 13", "Blinker 零代码迁移\n6 道证据链验证题"),
    ]
    for idx, (num, desc) in enumerate(final_metrics):
        x = 64 + idx * 294
        add_card(s12, x, 168, 270, 224, C["card_dark"], C["card_dark_border"])
        add_box(
            s12,
            num,
            x + 14,
            196,
            242,
            56,
            30,
            bold=True,
            color=C["soft"],
            align="center",
        )
        add_box(
            s12,
            desc,
            x + 18,
            274,
            234,
            96,
            17,
            color=C["white"],
            align="center",
            line_spacing=1.32,
        )
    add_card(s12, 64, 434, 1152, 164, C["card_dark"], C["card_dark_border"])
    add_box(
        s12,
        "接下来进入现场实机演示 · 欢迎老师围绕冻结仓库随机出题\n"
        "每一条结论均可现场展开图谱路径与逐字原文出处核验",
        88,
        456,
        1104,
        82,
        22,
        bold=True,
        color=C["white"],
        align="center",
        line_spacing=1.38,
    )
    add_box(
        s12,
        "感谢各位老师聆听，敬请批评指正！",
        88,
        548,
        1104,
        36,
        18,
        bold=True,
        color=C["soft"],
        align="center",
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output))
    print(f"EXPORTED_PPTX={output} slides={len(prs.slides)} realname={realname}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "ItsDangerous-期末汇报.pptx",
    )
    parser.add_argument("--realname", action="store_true")
    parser.add_argument("--roster", type=Path)
    args = parser.parse_args()
    build_deck(args.output, realname=args.realname, roster_path=args.roster)


if __name__ == "__main__":
    main()
