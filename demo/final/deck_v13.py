"""Build the desensitized 12-slide HistoryKG v13 defense rehearsal deck."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

from PIL import Image as PILImage
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
FINAL_DIR = Path(__file__).resolve().parent
STAGE4_DIR = ROOT.parent / "实验记录" / "stage4-工作台浏览器验收"
FIGURE_DIR = FINAL_DIR / "figures"
PREVIEW_DIR = FINAL_DIR / "previews"
RENDER_DIR = ROOT.parent / ".local" / "stage5-deck-render"

PX = 1.0 / 96.0
FONT = "Hiragino Sans GB"

COLORS = {
    "paper": "#F5F7F3",
    "white": "#FFFFFF",
    "ink": "#10231E",
    "muted": "#58665F",
    "faint": "#E5EAE5",
    "line": "#CBD5CE",
    "dark": "#063B32",
    "dark_2": "#0D4A40",
    "mint": "#A7E3D5",
    "green": "#0F766E",
    "green_2": "#159C8B",
    "green_pale": "#E2F2EC",
    "blue": "#2459A9",
    "blue_2": "#5B8FD9",
    "blue_pale": "#E8EFFA",
    "gold": "#B88A24",
    "gold_2": "#D8A93B",
    "gold_pale": "#F6EDD3",
    "red": "#B42318",
    "red_pale": "#FBE9E7",
    "gray": "#8B9892",
    "gray_2": "#B8C2BD",
    "slate": "#334A43",
}


def px(value: float):
    return Inches(value * PX)


def point_size(px_value: float):
    return Pt(round(px_value * 0.75 * 2) / 2)


def color(hex_value: str) -> RGBColor:
    text = hex_value.lstrip("#")
    return RGBColor(int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def load_json(relative_path: str) -> dict:
    return json.loads((ROOT / relative_path).read_text(encoding="utf-8"))


def _set_font(run, size_px: float, bold: bool, hex_color: str) -> None:
    run.font.name = FONT
    east_asian = OxmlElement("a:ea")
    east_asian.set("typeface", FONT)
    run._r.get_or_add_rPr().append(east_asian)
    run.font.size = point_size(size_px)
    run.font.bold = bold
    run.font.color.rgb = color(hex_color)


def add_text(
    slide,
    text: str,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    size_px: float = 18,
    bold: bool = False,
    hex_color: str = COLORS["ink"],
    align: str = "left",
    valign: str = "top",
    line_spacing: float = 1.12,
    name: str | None = None,
):
    shape = slide.shapes.add_textbox(px(left), px(top), px(width), px(height))
    if name:
        shape.name = name
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = px(1)
    frame.margin_right = px(1)
    frame.margin_top = px(1)
    frame.margin_bottom = px(1)
    frame.vertical_anchor = {
        "top": MSO_ANCHOR.TOP,
        "middle": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }[valign]
    alignment = {
        "left": PP_ALIGN.LEFT,
        "center": PP_ALIGN.CENTER,
        "right": PP_ALIGN.RIGHT,
    }[align]
    lines = text.split("\n")
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.alignment = alignment
        paragraph.line_spacing = line_spacing
        paragraph.space_before = Pt(0)
        paragraph.space_after = Pt(0)
        run = paragraph.add_run()
        run.text = line
        _set_font(run, size_px, bold, hex_color)
    return shape


def add_rect(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: str = COLORS["white"],
    border: str | None = COLORS["line"],
    radius: float = 0.06,
    shape_type=MSO_SHAPE.ROUNDED_RECTANGLE,
):
    shape = slide.shapes.add_shape(shape_type, px(left), px(top), px(width), px(height))
    if shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
        shape.adjustments[0] = radius
    shape.fill.solid()
    shape.fill.fore_color.rgb = color(fill)
    if border:
        shape.line.color.rgb = color(border)
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    try:
        shape.shadow.inherit = False
    except AttributeError:
        pass
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)
    return shape


def add_line(
    slide,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    line_color: str = COLORS["line"],
    width_pt: float = 1.2,
):
    shape = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, px(x1), px(y1), px(x2), px(y2)
    )
    shape.line.color.rgb = color(line_color)
    shape.line.width = Pt(width_pt)
    return shape


def add_arrow(
    slide,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    fill: str = COLORS["green"],
):
    return add_rect(
        slide,
        left,
        top,
        width,
        height,
        fill=fill,
        border=None,
        shape_type=MSO_SHAPE.RIGHT_ARROW,
    )


def set_slide_background(slide, hex_color: str) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color(hex_color)


def add_header(
    slide,
    *,
    number: int,
    kicker: str,
    title: str,
    subtitle: str,
    dark: bool = False,
) -> None:
    title_color = COLORS["white"] if dark else COLORS["ink"]
    subtitle_color = COLORS["mint"] if dark else COLORS["muted"]
    kicker_color = COLORS["mint"] if dark else COLORS["green"]
    add_text(
        slide,
        kicker,
        64,
        22,
        900,
        24,
        size_px=14,
        bold=True,
        hex_color=kicker_color,
    )
    add_text(
        slide,
        f"{number:02d} / 12",
        1138,
        22,
        78,
        24,
        size_px=12,
        bold=True,
        hex_color=kicker_color,
        align="right",
    )
    add_text(
        slide,
        title,
        64,
        55,
        1152,
        48,
        size_px=42,
        bold=True,
        hex_color=title_color,
        line_spacing=1.0,
        name="Title",
    )
    subtitle_shape = add_text(
        slide,
        subtitle,
        64,
        112,
        1140,
        34,
        size_px=22,
        hex_color=subtitle_color,
        line_spacing=1.1,
        name="Subtitle",
    )
    subtitle_shape.text_frame.margin_top = 0
    add_rect(
        slide,
        64,
        153,
        1152,
        1.2,
        fill=COLORS["mint"] if dark else COLORS["line"],
        border=None,
        shape_type=MSO_SHAPE.RECTANGLE,
    )


def add_footer(slide, source: str, *, dark: bool = False) -> None:
    add_text(
        slide,
        "HistoryKG v13 脱敏彩排候选    第九组    选题三",
        64,
        682,
        620,
        20,
        size_px=11,
        hex_color=COLORS["mint"] if dark else COLORS["gray"],
    )
    add_text(
        slide,
        source,
        700,
        682,
        510,
        20,
        size_px=11,
        hex_color=COLORS["mint"] if dark else COLORS["gray"],
        align="right",
    )


def add_notes(slide, notes: str) -> None:
    slide.notes_slide.notes_text_frame.text = notes.strip()


def add_picture_fit(
    slide,
    image_path: Path,
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    border: bool = True,
):
    with PILImage.open(image_path) as source:
        image_width, image_height = source.size
    box_ratio = width / height
    image_ratio = image_width / image_height
    if image_ratio > box_ratio:
        draw_width = width
        draw_height = width / image_ratio
    else:
        draw_height = height
        draw_width = height * image_ratio
    draw_left = left + (width - draw_width) / 2
    draw_top = top + (height - draw_height) / 2
    picture = slide.shapes.add_picture(
        str(image_path),
        px(draw_left),
        px(draw_top),
        px(draw_width),
        px(draw_height),
    )
    if border:
        picture.line.color.rgb = color(COLORS["line"])
        picture.line.width = Pt(1)
    return picture


def add_picture_crop_fit(
    slide,
    image_path: Path,
    crop_box: tuple[int, int, int, int],
    left: float,
    top: float,
    width: float,
    height: float,
    *,
    border: bool = True,
):
    with PILImage.open(image_path) as source:
        cropped = source.crop(crop_box)
        buffer = io.BytesIO()
        cropped.save(buffer, format="PNG")
        buffer.seek(0)
        image_width, image_height = cropped.size
    box_ratio = width / height
    image_ratio = image_width / image_height
    if image_ratio > box_ratio:
        draw_width = width
        draw_height = width / image_ratio
    else:
        draw_height = height
        draw_width = height * image_ratio
    draw_left = left + (width - draw_width) / 2
    draw_top = top + (height - draw_height) / 2
    picture = slide.shapes.add_picture(
        buffer,
        px(draw_left),
        px(draw_top),
        px(draw_width),
        px(draw_height),
    )
    if border:
        picture.line.color.rgb = color(COLORS["line"])
        picture.line.width = Pt(1)
    return picture


def _set_cell_border(cell, hex_value: str = "D8DFD9", width_emu: str = "6350") -> None:
    properties = cell._tc.get_or_add_tcPr()
    for edge_name in ("lnL", "lnR", "lnT", "lnB"):
        for existing in properties.findall(qn(f"a:{edge_name}")):
            properties.remove(existing)
        line_element = OxmlElement(f"a:{edge_name}")
        line_element.set("w", width_emu)
        line_element.set("cap", "flat")
        line_element.set("cmpd", "sng")
        line_element.set("algn", "ctr")
        solid_fill = OxmlElement("a:solidFill")
        srgb = OxmlElement("a:srgbClr")
        srgb.set("val", hex_value.lstrip("#"))
        solid_fill.append(srgb)
        line_element.append(solid_fill)
        properties.append(line_element)


def add_table(
    slide,
    values: list[list[str]],
    column_widths: list[float],
    left: float,
    top: float,
    row_height: float,
    *,
    body_size: float = 17,
    header_size: float = 14,
    highlight_column: int | None = None,
    left_columns: set[int] | None = None,
):
    row_count = len(values)
    column_count = len(column_widths)
    table_width = sum(column_widths)
    table_height = row_height * row_count
    shape = slide.shapes.add_table(
        row_count,
        column_count,
        px(left),
        px(top),
        px(table_width),
        px(table_height),
    )
    table = shape.table
    table.horz_banding = False
    table.vert_banding = False
    for column_index, width_value in enumerate(column_widths):
        table.columns[column_index].width = px(width_value)
    for row_index in range(row_count):
        table.rows[row_index].height = px(row_height)

    left_columns = left_columns or {0}
    for row_index, row in enumerate(values):
        for column_index, cell_value in enumerate(row):
            cell = table.cell(row_index, column_index)
            cell.margin_left = px(10)
            cell.margin_right = px(10)
            cell.margin_top = px(4)
            cell.margin_bottom = px(4)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            if row_index == 0:
                cell.fill.fore_color.rgb = color(COLORS["dark"])
            elif highlight_column is not None and column_index == highlight_column:
                cell.fill.fore_color.rgb = color(COLORS["green_pale"])
            elif row_index % 2 == 0:
                cell.fill.fore_color.rgb = color("#F0F4F1")
            else:
                cell.fill.fore_color.rgb = color(COLORS["white"])
            _set_cell_border(cell)
            frame = cell.text_frame
            frame.clear()
            frame.word_wrap = True
            alignment = PP_ALIGN.LEFT if column_index in left_columns else PP_ALIGN.CENTER
            if row_index == 0:
                alignment = PP_ALIGN.LEFT if column_index == 0 else PP_ALIGN.CENTER
            for line_index, line in enumerate(str(cell_value).split("\n")):
                paragraph = frame.paragraphs[0] if line_index == 0 else frame.add_paragraph()
                paragraph.alignment = alignment
                paragraph.line_spacing = 1.05
                paragraph.space_before = Pt(0)
                paragraph.space_after = Pt(0)
                run = paragraph.add_run()
                run.text = line
                is_header = row_index == 0
                _set_font(
                    run,
                    header_size if is_header else body_size,
                    is_header or (highlight_column is not None and column_index == highlight_column),
                    COLORS["white"] if is_header else COLORS["ink"],
                )
    return shape


def add_page(
    presentation: Presentation,
    *,
    number: int,
    kicker: str,
    title: str,
    subtitle: str,
    source: str,
    notes: str,
    dark: bool = False,
):
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    set_slide_background(slide, COLORS["dark"] if dark else COLORS["paper"])
    add_header(
        slide,
        number=number,
        kicker=kicker,
        title=title,
        subtitle=subtitle,
        dark=dark,
    )
    add_footer(slide, source, dark=dark)
    add_notes(slide, notes)
    return slide


def add_cover_graph(slide) -> None:
    nodes = {
        "Project": (758, 236),
        "Decision": (686, 368),
        "Issue": (836, 166),
        "PullRequest": (1006, 206),
        "Developer": (1160, 298),
        "Commit": (984, 348),
        "File": (1114, 448),
        "Function": (1000, 536),
        "Release": (842, 496),
    }
    edges = [
        ("Project", "Decision"),
        ("Project", "Issue"),
        ("Project", "Release"),
        ("Decision", "Issue"),
        ("Issue", "PullRequest"),
        ("Developer", "PullRequest"),
        ("PullRequest", "Commit"),
        ("Commit", "File"),
        ("File", "Function"),
        ("Commit", "Release"),
    ]
    for start_name, end_name in edges:
        start_x, start_y = nodes[start_name]
        end_x, end_y = nodes[end_name]
        add_line(
            slide,
            start_x,
            start_y,
            end_x,
            end_y,
            line_color="#2C6A5E",
            width_pt=1.4,
        )
    for node_name, (center_x, center_y) in nodes.items():
        add_rect(
            slide,
            center_x - 53,
            center_y - 18,
            106,
            36,
            fill="#0A4A3F",
            border="#3E8174",
            radius=0.28,
        )
        add_text(
            slide,
            node_name,
            center_x - 51,
            center_y - 16,
            102,
            32,
            size_px=11,
            bold=True,
            hex_color=COLORS["mint"],
            align="center",
            valign="middle",
        )
    add_text(
        slide,
        "9 类实体\n14 类关系",
        835,
        585,
        240,
        60,
        size_px=20,
        bold=True,
        hex_color=COLORS["white"],
        align="center",
        line_spacing=1.16,
    )


def add_numbered_step(
    slide,
    number: str,
    heading: str,
    body: str,
    left: float,
    top: float,
    width: float,
    *,
    accent: str = COLORS["green"],
) -> None:
    add_rect(
        slide,
        left,
        top,
        44,
        44,
        fill=accent,
        border=None,
        shape_type=MSO_SHAPE.OVAL,
    )
    add_text(
        slide,
        number,
        left,
        top + 10,
        44,
        24,
        size_px=16,
        bold=True,
        hex_color=COLORS["white"],
        align="center",
    )
    add_text(
        slide,
        heading,
        left + 60,
        top,
        width - 60,
        28,
        size_px=20,
        bold=True,
    )
    add_text(
        slide,
        body,
        left + 60,
        top + 31,
        width - 60,
        54,
        size_px=15.5,
        hex_color=COLORS["muted"],
        line_spacing=1.15,
    )


def build_deck(output: Path, *, render_previews: bool = True) -> Path:
    stage3 = load_json("evaluation/kg-agent-20261205/stage3_summary.json")
    followup = load_json(
        "evaluation/itsdangerous-v2-20261126/same-corpus-followup-20261204.json"
    )
    extraction = load_json(
        "evaluation/itsdangerous-v2-20261126/extraction-v2-summary.json"
    )
    scaling = load_json(
        "evaluation/itsdangerous-v2-20261126/scaling-benchmark.json"
    )
    incremental = load_json(
        "evaluation/itsdangerous-v2-20261126/incremental-summary.json"
    )
    blinker = load_json(
        "evaluation/itsdangerous-v2-20261126/blinker-generalization.json"
    )

    online_shot = STAGE4_DIR / "online_trace_expanded_1280x720.png"
    offline_shot = STAGE4_DIR / "offline_evidence_only_1280x720.png"
    external_shot = STAGE4_DIR / "external_out_of_scope_1280x720.png"
    for image_path in (online_shot, offline_shot, external_shot):
        if not image_path.is_file():
            raise FileNotFoundError(f"缺少阶段 4 截图：{image_path}")

    presentation = Presentation()
    presentation.slide_width = Inches(1280 * PX)
    presentation.slide_height = Inches(720 * PX)
    presentation.core_properties.title = "HistoryKG v13 期末汇报脱敏彩排候选"
    presentation.core_properties.subject = "图谱赋能的 GitHub 软件演化历史问答"
    presentation.core_properties.author = "第九组"
    presentation.core_properties.last_modified_by = "第九组"

    # 01 Cover
    cover = presentation.slides.add_slide(presentation.slide_layouts[6])
    set_slide_background(cover, COLORS["dark"])
    add_text(
        cover,
        "v13 脱敏彩排候选",
        64,
        30,
        260,
        28,
        size_px=15,
        bold=True,
        hex_color=COLORS["mint"],
    )
    add_text(
        cover,
        "HistoryKG",
        64,
        168,
        650,
        92,
        size_px=82,
        bold=True,
        hex_color=COLORS["white"],
        line_spacing=0.94,
        name="Title",
    )
    add_text(
        cover,
        "把 GitHub 的讨论、代码、提交与发布\n变成可导航、可逐字核验的知识图谱",
        64,
        276,
        650,
        92,
        size_px=26,
        bold=True,
        hex_color=COLORS["mint"],
        line_spacing=1.18,
        name="Subtitle",
    )
    add_text(
        cover,
        "从单轮固定窗口流水线，升级到图谱赋能 LLM 自主查证",
        64,
        394,
        640,
        42,
        size_px=19,
        hex_color=COLORS["white"],
    )
    add_rect(
        cover,
        64,
        474,
        6,
        92,
        fill=COLORS["gold_2"],
        border=None,
        radius=0,
        shape_type=MSO_SHAPE.RECTANGLE,
    )
    add_text(
        cover,
        "答案、关系路径与冻结原文放在同一页\n在线多步查证，离线零模型调用兜底",
        90,
        472,
        590,
        96,
        size_px=18,
        hex_color=COLORS["white"],
        line_spacing=1.28,
    )
    add_text(
        cover,
        "复旦大学《知识图谱概念与技术》2026 秋    第九组    选题三    P4 主讲",
        64,
        642,
        1120,
        28,
        size_px=15,
        hex_color=COLORS["mint"],
    )
    add_text(
        cover,
        "01 / 12",
        1150,
        642,
        66,
        28,
        size_px=13,
        bold=True,
        hex_color=COLORS["mint"],
        align="right",
    )
    add_cover_graph(cover)
    add_notes(
        cover,
        "开场先给结论：HistoryKG 把开源项目演化史中的讨论、提交、代码和发布关系做成图谱。"
        "新版让模型沿图谱自主查证，但每条结论仍必须绑定冻结原文。"
        "今天由 P4 主讲，课程保底实名版仍是 v12.2，本页是 v13 脱敏彩排候选。",
    )

    # 02 Working workbench
    slide = add_page(
        presentation,
        number=2,
        kicker="现场演示",
        title="先看现场：一次可复核的图谱查证",
        subtitle="默认智能图谱查证，模型通道失败时切离线只查证据",
        source="来源：阶段 4 浏览器验收，Chrome 158，1280×720",
        notes=(
            "这一页直接切到运行中的工作台。先读问题与答案，再展开查证轨迹。"
            "强调页面同时给出关系路径、逐字引文和新增模型调用次数。"
            "如果现场模型失败，马上切到只查证据模式。"
        ),
    )
    add_text(
        slide,
        "16.681 秒",
        64,
        190,
        310,
        66,
        size_px=46,
        bold=True,
        hex_color=COLORS["green"],
    )
    add_text(
        slide,
        "点击到首屏结果，3 步查证，2 轮工具",
        64,
        255,
        340,
        30,
        size_px=17,
        hex_color=COLORS["muted"],
    )
    add_numbered_step(
        slide,
        "1",
        "查图谱目录",
        "先按迁移关键词找 PR、文件和版本实体",
        64,
        316,
        392,
    )
    add_numbered_step(
        slide,
        "2",
        "沿关系查原文",
        "打开 PR #326、合并提交和正式版原文",
        64,
        404,
        392,
        accent=COLORS["blue"],
    )
    add_numbered_step(
        slide,
        "3",
        "回绑证据池",
        "最终论点只引用本次实际读过的 passage_id",
        64,
        492,
        392,
        accent=COLORS["gold"],
    )
    add_picture_fit(slide, online_shot, 500, 178, 716, 403)
    for index, (label, value) in enumerate(
        [
            ("关系路径", "8 条"),
            ("逐字引文", "8 条"),
            ("查证步数", "3 步"),
            ("模型调用", "3 次"),
        ]
    ):
        box_left = 500 + index * 181
        add_rect(
            slide,
            box_left,
            591,
            169,
            55,
            fill=COLORS["white"],
            border=COLORS["line"],
            radius=0.08,
        )
        add_text(
            slide,
            label,
            box_left + 13,
            597,
            60,
            22,
            size_px=12.5,
            hex_color=COLORS["muted"],
        )
        add_text(
            slide,
            value,
            box_left + 82,
            594,
            72,
            28,
            size_px=21,
            bold=True,
            hex_color=COLORS["ink"],
            align="right",
        )
    add_text(
        slide,
        "离线兜底：1.423 秒，0 次新增模型调用",
        500,
        655,
        716,
        22,
        size_px=14,
        bold=True,
        hex_color=COLORS["green"],
        align="right",
    )

    # 03 Task difficulty
    slide = add_page(
        presentation,
        number=3,
        kicker="任务难点",
        title="难点在跨源链路，不在单段检索",
        subtitle="同一个问题要同时回答为什么改、怎么改、何时发布",
        source="来源：报告第 2 节与第 5.6 节失分诊断",
        notes=(
            "老师问一个看似简单的项目考古问题，背后通常有六跳。"
            "讨论说明动机，PR 说明合并，提交和补丁说明真实改动，正式版说明发布边界。"
            "单轮检索把片段一次塞入固定窗口，链路一长就容易漏读或混读。"
        ),
    )
    chain = [
        ("Decision", "为什么改"),
        ("Issue", "谁提出"),
        ("PullRequest", "如何合并"),
        ("Commit", "实际改了什么"),
        ("File", "哪些旧配置被删除"),
        ("Release", "最早进入哪个正式版"),
    ]
    for index, (entity, question) in enumerate(chain):
        node_top = 184 + index * 72
        add_rect(
            slide,
            82,
            node_top,
            250,
            52,
            fill=COLORS["white"],
            border=COLORS["line"],
            radius=0.08,
        )
        add_text(
            slide,
            entity,
            98,
            node_top + 13,
            216,
            26,
            size_px=17,
            bold=True,
            hex_color=COLORS["green"],
        )
        add_text(
            slide,
            question,
            354,
            node_top + 9,
            330,
            31,
            size_px=18,
            hex_color=COLORS["ink"],
        )
        if index < len(chain) - 1:
            add_line(
                slide,
                206,
                node_top + 52,
                206,
                node_top + 72,
                line_color=COLORS["green_2"],
                width_pt=2,
            )
            add_rect(
                slide,
                201,
                node_top + 67,
                10,
                10,
                fill=COLORS["green_2"],
                border=None,
                shape_type=MSO_SHAPE.OVAL,
            )

    add_rect(
        slide,
        746,
        178,
        470,
        400,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.035,
    )
    add_text(
        slide,
        "三类最容易混的边界",
        772,
        194,
        418,
        34,
        size_px=23,
        bold=True,
    )
    boundary_rows = [
        ("文本声称", "不等于官方关闭", "PR 正文写 closes，不等于 GraphQL 已记录 Issue 关闭"),
        ("同号实体", "Issue #N 不等于 PR #N", "必须回到规范 ref 与实体类型后再查"),
        ("同文件定义", "不等于本次改动", "函数在文件里存在，不代表补丁改了这一行"),
    ]
    for index, (left_label, strong_label, body) in enumerate(boundary_rows):
        row_top = 249 + index * 100
        add_rect(
            slide,
            772,
            row_top,
            5,
            76,
            fill=COLORS["red"] if index < 2 else COLORS["gold"],
            border=None,
            radius=0,
            shape_type=MSO_SHAPE.RECTANGLE,
        )
        add_text(
            slide,
            left_label,
            792,
            row_top,
            112,
            26,
            size_px=15,
            bold=True,
            hex_color=COLORS["muted"],
        )
        add_text(
            slide,
            strong_label,
            904,
            row_top - 2,
            286,
            30,
            size_px=18,
            bold=True,
            hex_color=COLORS["red"] if index < 2 else COLORS["gold"],
        )
        add_text(
            slide,
            body,
            792,
            row_top + 34,
            392,
            41,
            size_px=14,
            hex_color=COLORS["muted"],
            line_spacing=1.13,
        )
    add_text(
        slide,
        "单轮系统的瓶颈",
        772,
        604,
        360,
        25,
        size_px=15,
        bold=True,
        hex_color=COLORS["green"],
    )
    add_text(
        slide,
        "一次 top-k 检索后直接作答，跨到第三、四份来源时就没有继续找的自由度",
        772,
        631,
        400,
        45,
        size_px=14.5,
        hex_color=COLORS["muted"],
        line_spacing=1.15,
    )

    # 04 Schema and evidence
    slide = add_page(
        presentation,
        number=4,
        kicker="知识图谱与证据",
        title="图谱负责导航，证据分级负责守门",
        subtitle="9 类实体和 14 类关系把跨源链路变成可走的路径",
        source="来源：报告第 3.2、3.3、4.5 节",
        notes=(
            "这一页讲清两层。第一层是 Schema，实体和关系让模型知道先看哪里。"
            "第二层是五级证据，文本声称、AST、Git、GraphQL 和官方 API 不能互相冒充。"
            "底部再说明单轮和 Agent 的架构差别。"
        ),
    )
    add_text(
        slide,
        "一条可走的主链",
        64,
        182,
        500,
        30,
        size_px=22,
        bold=True,
    )
    chain_nodes = [
        (64, 246, 176, "Decision", COLORS["gold_pale"], COLORS["gold"]),
        (276, 246, 176, "Issue", COLORS["blue_pale"], COLORS["blue"]),
        (488, 246, 192, "PullRequest", COLORS["blue_pale"], COLORS["blue"]),
        (716, 246, 176, "Commit", COLORS["green_pale"], COLORS["green"]),
        (64, 346, 176, "File", COLORS["green_pale"], COLORS["green"]),
        (276, 346, 176, "Function", COLORS["green_pale"], COLORS["green"]),
        (488, 346, 192, "Release", COLORS["gold_pale"], COLORS["gold"]),
        (716, 346, 176, "Developer", COLORS["white"], COLORS["muted"]),
        (64, 446, 828, "Project", COLORS["white"], COLORS["muted"]),
    ]
    for node_left, node_top, node_width, label, fill, border in chain_nodes:
        add_rect(
            slide,
            node_left,
            node_top,
            node_width,
            58,
            fill=fill,
            border=border,
            radius=0.12,
        )
        add_text(
            slide,
            label,
            node_left + 10,
            node_top + 16,
            node_width - 20,
            26,
            size_px=16,
            bold=True,
            hex_color=COLORS["ink"],
            align="center",
        )
    for start_x, start_y, end_x, end_y in [
        (240, 275, 276, 275),
        (452, 275, 488, 275),
        (680, 275, 716, 275),
        (240, 375, 276, 375),
        (452, 375, 488, 375),
        (680, 375, 716, 375),
    ]:
        add_arrow(slide, start_x, start_y - 7, end_x - start_x, 14, fill=COLORS["gray"])
    add_text(
        slide,
        "14 类关系",
        64,
        521,
        120,
        24,
        size_px=14,
        bold=True,
        hex_color=COLORS["muted"],
    )
    add_text(
        slide,
        "ADDRESSES    CLAIMS_TO_CLOSE    CLOSES    MERGED_AS    TOUCHES\n"
        "REACHABLE_IN    DEFINES    AUTHORED    CONTAINS    MENTIONS\n"
        "REVIEWS    COMMENTS_ON    DECIDES    REFERENCES",
        190,
        519,
        700,
        66,
        size_px=12.5,
        hex_color=COLORS["slate"],
        line_spacing=1.28,
    )

    add_rect(
        slide,
        930,
        178,
        286,
        470,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.035,
    )
    add_text(
        slide,
        "五级证据",
        952,
        194,
        244,
        32,
        size_px=23,
        bold=True,
    )
    tiers = [
        ("1", "官方 API", "发布、状态、合并字段", COLORS["green"]),
        ("2", "GraphQL", "Closes 官方关闭边", COLORS["blue"]),
        ("3", "冻结 Git", "MergedAs、Touches、ReachableIn", COLORS["gold"]),
        ("4", "AST 与源码", "静态结构，不等于本次改动", COLORS["slate"]),
        ("5", "文本声称", "只能证明说过什么", COLORS["red"]),
    ]
    for index, (rank, heading, body, accent) in enumerate(tiers):
        row_top = 242 + index * 72
        add_rect(
            slide,
            952,
            row_top,
            5,
            52,
            fill=accent,
            border=None,
            radius=0,
            shape_type=MSO_SHAPE.RECTANGLE,
        )
        add_text(
            slide,
            rank,
            968,
            row_top,
            22,
            26,
            size_px=14,
            bold=True,
            hex_color=accent,
        )
        add_text(
            slide,
            heading,
            994,
            row_top - 2,
            194,
            27,
            size_px=17,
            bold=True,
            hex_color=COLORS["ink"],
        )
        add_text(
            slide,
            body,
            994,
            row_top + 26,
            194,
            34,
            size_px=12.2,
            hex_color=COLORS["muted"],
            line_spacing=1.05,
        )
    add_text(
        slide,
        "强度从高到低",
        952,
        610,
        220,
        26,
        size_px=13,
        bold=True,
        hex_color=COLORS["green"],
        align="right",
    )

    add_rect(
        slide,
        64,
        585,
        828,
        76,
        fill=COLORS["dark"],
        border=None,
        radius=0.045,
    )
    add_text(
        slide,
        "单轮",
        86,
        601,
        88,
        28,
        size_px=18,
        bold=True,
        hex_color=COLORS["mint"],
    )
    add_text(
        slide,
        "一次检索，一次作答",
        172,
        601,
        224,
        28,
        size_px=17,
        hex_color=COLORS["white"],
    )
    add_arrow(slide, 416, 607, 54, 17, fill=COLORS["gold_2"])
    add_text(
        slide,
        "Agent",
        488,
        601,
        82,
        28,
        size_px=18,
        bold=True,
        hex_color=COLORS["mint"],
    )
    add_text(
        slide,
        "5 个工具，最多 6 轮，证据自动登记",
        566,
        601,
        304,
        28,
        size_px=16,
        hex_color=COLORS["white"],
    )

    # 05 Extraction
    slide = add_page(
        presentation,
        number=5,
        kicker="真实知识抽取",
        title="V2 去掉误报，也保留了召回代价",
        subtitle="不是所有指标都上升，优势主要来自误报减少和运行覆盖提高",
        source="来源：extraction-v2-summary.json",
        notes=(
            "orig30 的精确率从 40.0% 提高到 66.7%，误报从 15 条降到 5 条，召回不变。"
            "heldout20 的精确率从 52.9% 提高到 75.0%，同样主要少报错。"
            "但两版都成功覆盖的 18 个讨论里，召回从 81.8% 降到 72.7%，这是真实代价。"
        ),
    )
    add_table(
        slide,
        [
            ["数据集", "版本", "精确率", "召回率", "误报数"],
            ["orig30", "V1", "40.0%", "55.6%", "15"],
            ["orig30", "V2", "66.7%", "55.6%", "5"],
            ["heldout20", "V1", "52.9%", "64.3%", "8"],
            ["heldout20", "V2", "75.0%", "64.3%", "3"],
        ],
        [166, 110, 136, 136, 136],
        64,
        196,
        66,
        body_size=18,
        header_size=14.5,
        highlight_column=4,
        left_columns={0},
    )
    add_text(
        slide,
        "端到端覆盖",
        64,
        544,
        240,
        31,
        size_px=21,
        bold=True,
    )
    add_text(
        slide,
        "heldout20 成功模型块：V1 18 / 20，V2 20 / 20",
        64,
        580,
        600,
        30,
        size_px=16.5,
        hex_color=COLORS["muted"],
    )
    add_text(
        slide,
        "V1 另有 2 个失败块，端到端计入漏抽",
        64,
        610,
        600,
        27,
        size_px=14,
        hex_color=COLORS["gray"],
    )
    add_rect(
        slide,
        780,
        180,
        436,
        458,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.035,
    )
    add_text(
        slide,
        "诚实误差分析",
        804,
        198,
        388,
        34,
        size_px=23,
        bold=True,
    )
    error_items = [
        ("误报", "orig30 15→5，heldout20 8→3", COLORS["green"]),
        ("召回", "共同成功子集 81.8%→72.7%", COLORS["red"]),
        ("覆盖", "heldout20 失败块 2→0", COLORS["blue"]),
        ("边界", "单仓库、小样本，不外推通用上限", COLORS["gold"]),
    ]
    for index, (label, body, accent) in enumerate(error_items):
        item_top = 254 + index * 86
        add_rect(
            slide,
            804,
            item_top,
            5,
            56,
            fill=accent,
            border=None,
            radius=0,
            shape_type=MSO_SHAPE.RECTANGLE,
        )
        add_text(
            slide,
            label,
            824,
            item_top - 1,
            72,
            27,
            size_px=15,
            bold=True,
            hex_color=accent,
        )
        add_text(
            slide,
            body,
            902,
            item_top - 2,
            284,
            56,
            size_px=15.5,
            hex_color=COLORS["ink"],
            line_spacing=1.12,
        )

    # 06 Four-way comparison
    slide = add_page(
        presentation,
        number=6,
        kicker="核心实验一",
        title="同资料 5 题：追平 Codex，快约 11.6 倍",
        subtitle="从纯文本 RAG 到图谱赋能 Agent，答案正确率和等待时间同时改善",
        source="来源：same-corpus-followup-20261204.json；阶段 1–3 实验记录",
        notes=(
            "这五题使用同一份冻结资料。纯文本 7/13，单轮图谱 11/13，本地 Codex 13/13，"
            "新版 Agent 也达到 13/13。Agent 中位 5.35 秒，本地 Codex 中位 61.80 秒。"
            "强调这是小样本，模型与工具也不同，不能说成图谱的单因素效应。"
        ),
    )
    add_text(
        slide,
        "准确率",
        76,
        178,
        160,
        24,
        size_px=13,
        bold=True,
        hex_color=COLORS["muted"],
    )
    for percent in (25, 50, 75, 100):
        grid_y = 520 - percent * 2.45
        add_line(slide, 150, grid_y, 1152, grid_y, line_color="#DDE4DE", width_pt=0.8)
        add_text(
            slide,
            f"{percent}%",
            86,
            grid_y - 10,
            52,
            20,
            size_px=11,
            hex_color=COLORS["gray"],
            align="right",
        )
    bars = [
        (
            "纯文本 RAG",
            followup["arms"]["A"]["points"],
            followup["max_points"],
            followup["arms"]["A"]["median_seconds"],
            COLORS["gray"],
        ),
        (
            "单轮图谱",
            followup["arms"]["B"]["points"],
            followup["max_points"],
            followup["arms"]["B"]["median_seconds"],
            COLORS["blue_2"],
        ),
        (
            "本地 Codex",
            followup["arms"]["Codex"]["points"],
            followup["max_points"],
            followup["arms"]["Codex"]["median_seconds"],
            COLORS["gold_2"],
        ),
        (
            "图谱 Agent",
            stage3["groups"]["A"]["kg_agent"]["score"],
            stage3["groups"]["A"]["kg_agent"]["maximum"],
            stage3["groups"]["A"]["kg_agent"]["median_s"],
            COLORS["green"],
        ),
    ]
    positions = [172, 414, 656, 898]
    bar_width = 164
    baseline = 520
    for x_pos, (label, score, maximum, median, bar_color) in zip(positions, bars):
        ratio = score / maximum
        bar_height = max(8, ratio * 245)
        add_rect(
            slide,
            x_pos,
            baseline - bar_height,
            bar_width,
            bar_height,
            fill=bar_color,
            border=None,
            radius=0.045,
        )
        add_text(
            slide,
            f"{ratio * 100:.1f}%",
            x_pos - 4,
            baseline - bar_height - 34,
            bar_width + 8,
            30,
            size_px=19,
            bold=True,
            hex_color=bar_color,
            align="center",
        )
        add_text(
            slide,
            f"{score:g}/{maximum}",
            x_pos,
            baseline + 12,
            bar_width,
            28,
            size_px=18,
            bold=True,
            hex_color=COLORS["ink"],
            align="center",
        )
        add_text(
            slide,
            label,
            x_pos - 14,
            baseline + 43,
            bar_width + 28,
            28,
            size_px=15,
            bold=True,
            hex_color=COLORS["muted"],
            align="center",
        )
        add_text(
            slide,
            f"{median:.2f} 秒",
            x_pos - 10,
            baseline + 74,
            bar_width + 20,
            24,
            size_px=13,
            hex_color=COLORS["gray"],
            align="center",
        )
    add_rect(
        slide,
        64,
        625,
        1152,
        48,
        fill=COLORS["green_pale"],
        border=None,
        radius=0.08,
    )
    add_text(
        slide,
        "本地 Codex 61.803 秒    图谱 Agent 5.350 秒    中位等待缩短约 91%",
        88,
        635,
        846,
        26,
        size_px=16,
        bold=True,
        hex_color=COLORS["green"],
    )
    add_text(
        slide,
        "小样本，模型与工具不同",
        948,
        635,
        246,
        26,
        size_px=13,
        hex_color=COLORS["muted"],
        align="right",
    )

    # 07 A-F panorama
    slide = add_page(
        presentation,
        number=7,
        kicker="核心实验二",
        title="A–F 六组跃迁：D 组从 26.6% 到 95.3%",
        subtitle="不同题集按自身满分归一化，不把跨组数字相加成一个总分",
        source="来源：阶段 2 与阶段 3 总控摘要；各组原始题集与判据不同",
        notes=(
            "这一页给全景，不逐题念。A 是同资料五题，B 和 C 是两套高难无编号盲测，"
            "D 是严苛十二题，E 是 Blinker 跨仓，F 是修后新锁四题。"
            "E 的历史基线只有六题、十三分，不能和后两列十八分直接比。"
        ),
    )
    add_table(
        slide,
        [
            ["组", "题集与满分", "历史单轮", "阶段 2 Agent", "阶段 3 Agent"],
            ["A", "同资料 5 题 / 13", "11/13\n84.6%", "13/13\n100.0%", "13/13\n100.0%"],
            ["B", "高难盲测 I / 15", "11.5/15\n76.7%", "13/15\n86.7%", "14.5/15\n96.7%"],
            ["C", "高难盲测 II / 15", "8/15\n53.3%", "11/15\n73.3%", "14.5/15\n96.7%"],
            ["D", "严苛 12 题 / 32", "8.5/32\n26.6%", "26/32\n81.3%", "30.5/32\n95.3%"],
            ["E", "Blinker 8 题 / 18", "12/13*\n92.3%*", "16/18\n88.9%", "17.5/18\n97.2%"],
            ["F", "修后全新 4 题 / 12", "—", "—", "11.5/12\n95.8%"],
        ],
        [78, 310, 242, 242, 280],
        64,
        182,
        56,
        body_size=16,
        header_size=13.5,
        highlight_column=4,
        left_columns={1},
    )
    add_text(
        slide,
        "* E 的历史基线仅有 BL1–BL6 六题、满分 13，与阶段 2/3 的 18 分不同口径，只作方向参照",
        64,
        612,
        760,
        34,
        size_px=12.5,
        hex_color=COLORS["gray"],
    )
    add_rect(
        slide,
        840,
        612,
        376,
        38,
        fill=COLORS["gold_pale"],
        border=None,
        radius=0.1,
    )
    add_text(
        slide,
        "F 组在生产代码提交后才锁题",
        854,
        620,
        348,
        22,
        size_px=13,
        bold=True,
        hex_color=COLORS["gold"],
        align="center",
    )

    # 08 Ablation
    slide = add_page(
        presentation,
        number=8,
        kicker="同模型消融",
        title="21 题消融：55/57 对 52/57，19 题同分",
        subtitle="能讲清的只有 1 个内容净胜和 1 个超时差异，小样本不宣称显著",
        source="来源：stage3_summary.json 同模型配对消融；593/593 引文通过 Unicode 校验",
        notes=(
            "这页直面老师最尖锐的问题。图谱臂 55/57，文本臂 52/57，胜 2 平 19 负 0。"
            "但 D/A12 才是唯一由答案内容支持的内容净胜。F/F2 的差异来自文本臂第 7 步 ReadTimeout。"
            "图谱中位 13.708 秒，文本 11.557 秒，效率并不占优。"
        ),
    )
    add_text(
        slide,
        "图谱臂",
        76,
        200,
        120,
        30,
        size_px=18,
        bold=True,
        hex_color=COLORS["green"],
    )
    add_rect(
        slide,
        76,
        238,
        502,
        46,
        fill="#DDEBE6",
        border=None,
        radius=0.1,
    )
    add_rect(
        slide,
        76,
        238,
        502 * (55 / 57),
        46,
        fill=COLORS["green"],
        border=None,
        radius=0.1,
    )
    add_text(
        slide,
        "55/57",
        470,
        244,
        82,
        30,
        size_px=20,
        bold=True,
        hex_color=COLORS["white"],
        align="right",
    )
    add_text(
        slide,
        "文本臂",
        76,
        316,
        120,
        30,
        size_px=18,
        bold=True,
        hex_color=COLORS["blue"],
    )
    add_rect(
        slide,
        76,
        354,
        502,
        46,
        fill="#E1E9F6",
        border=None,
        radius=0.1,
    )
    add_rect(
        slide,
        76,
        354,
        502 * (52 / 57),
        46,
        fill=COLORS["blue"],
        border=None,
        radius=0.1,
    )
    add_text(
        slide,
        "52/57",
        444,
        360,
        82,
        30,
        size_px=20,
        bold=True,
        hex_color=COLORS["white"],
        align="right",
    )
    for index, (label, value, accent) in enumerate(
        [
            ("胜", "2", COLORS["green"]),
            ("平", "19", COLORS["muted"]),
            ("负", "0", COLORS["blue"]),
        ]
    ):
        left_pos = 76 + index * 174
        add_rect(
            slide,
            left_pos,
            434,
            156,
            82,
            fill=COLORS["white"],
            border=COLORS["line"],
            radius=0.08,
        )
        add_text(
            slide,
            label,
            left_pos + 14,
            444,
            42,
            24,
            size_px=13,
            hex_color=COLORS["muted"],
        )
        add_text(
            slide,
            value,
            left_pos + 54,
            438,
            88,
            45,
            size_px=32,
            bold=True,
            hex_color=accent,
            align="right",
        )
    add_text(
        slide,
        "中位耗时    13.708 秒 / 11.557 秒",
        76,
        540,
        410,
        27,
        size_px=15,
        hex_color=COLORS["muted"],
    )
    add_text(
        slide,
        "Unicode 引文    593 / 593",
        76,
        572,
        410,
        27,
        size_px=15,
        hex_color=COLORS["green"],
    )
    add_text(
        slide,
        "平均步数    3.19 / 3.24",
        76,
        604,
        410,
        27,
        size_px=15,
        hex_color=COLORS["muted"],
    )

    add_rect(
        slide,
        622,
        178,
        594,
        458,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.03,
    )
    add_text(
        slide,
        "怎么诚实讲",
        648,
        196,
        542,
        34,
        size_px=23,
        bold=True,
    )
    explanation_rows = [
        ("D/A12", "唯一内容净胜", "图谱臂补读到 PR 正文里的搜索动机，文本臂只给了合并与补丁", COLORS["green"]),
        ("F/F2", "运行稳定性差异", "文本臂第 7 步 ReadTimeout，没有合法首答，按规则 0/3", COLORS["red"]),
        ("19 题", "同分", "不能说成全面胜出，也不能把平局算成图谱胜题", COLORS["muted"]),
        ("0 负", "本批未输", "只描述这 21 题，不外推任意题集或任意仓库", COLORS["blue"]),
    ]
    for index, (tag, headline, body, accent) in enumerate(explanation_rows):
        row_top = 254 + index * 86
        add_text(
            slide,
            tag,
            648,
            row_top,
            70,
            25,
            size_px=14,
            bold=True,
            hex_color=accent,
        )
        add_text(
            slide,
            headline,
            724,
            row_top - 2,
            190,
            28,
            size_px=17,
            bold=True,
            hex_color=COLORS["ink"],
        )
        add_text(
            slide,
            body,
            724,
            row_top + 28,
            446,
            48,
            size_px=13.5,
            hex_color=COLORS["muted"],
            line_spacing=1.1,
        )
    add_rect(
        slide,
        648,
        597,
        538,
        28,
        fill=COLORS["gold_pale"],
        border=None,
        radius=0.18,
    )
    add_text(
        slide,
        "小样本，不做统计显著性宣称",
        660,
        602,
        514,
        19,
        size_px=13,
        bold=True,
        hex_color=COLORS["gold"],
        align="center",
    )

    # 09 Engineering
    slide = add_page(
        presentation,
        number=9,
        kicker="工程扩展性",
        title="工程扩展性：7.80×、1.19× 与 17.5/18",
        subtitle="同一套业务代码通过克隆压测、时序增量和第二仓库迁移",
        source="来源：scaling-benchmark.json；incremental-summary.json；blinker-generalization.json",
        notes=(
            "这一页给三个独立的工程证据。十倍克隆的按需检索 P50 是全图 23.52 秒、"
            "按需 3.02 秒，快 7.80 倍。T3 增量写入 2.60 秒，全量 3.09 秒，比值 1.19，图指纹一致。"
            "Blinker 零业务代码改造得到 3,396 个实体、5,958 条关系、5 条官方 Closes，八题 17.5/18。"
        ),
    )
    engineering_rows = [
        (
            "7.80 倍",
            "同一冻结图谱的 10 倍克隆",
            "40,670 实体 / 116,740 关系    按需检索 P50 23.52 秒降到 3.02 秒",
            COLORS["green"],
        ),
        (
            "1.19 倍",
            "T1 到 T3 的 Neo4j 增量写入",
            "T3 增量 2.604 秒，全量 3.088 秒    写入后的图指纹完全一致",
            COLORS["blue"],
        ),
        (
            "17.5/18",
            "Blinker 第二仓库零代码迁移",
            "3,396 实体 / 5,958 关系 / 5 条 GraphQL Closes    八题图谱得分",
            COLORS["gold"],
        ),
    ]
    for index, (metric, heading, body, accent) in enumerate(engineering_rows):
        row_top = 184 + index * 142
        add_text(
            slide,
            metric,
            64,
            row_top,
            260,
            66,
            size_px=44 if index < 2 else 38,
            bold=True,
            hex_color=accent,
        )
        add_text(
            slide,
            heading,
            342,
            row_top + 6,
            790,
            31,
            size_px=21,
            bold=True,
            hex_color=COLORS["ink"],
        )
        add_text(
            slide,
            body,
            342,
            row_top + 43,
            810,
            54,
            size_px=15,
            hex_color=COLORS["muted"],
            line_spacing=1.15,
        )
        if index < 2:
            add_line(
                slide,
                64,
                row_top + 112,
                1152,
                row_top + 112,
                line_color="#DDE4DE",
                width_pt=1,
            )
    add_rect(
        slide,
        64,
        592,
        1152,
        72,
        fill=COLORS["green_pale"],
        border=None,
        radius=0.05,
    )
    add_text(
        slide,
        "边界：10 倍压测是同一冻结图谱复制品；1.19 倍只算 Neo4j 写入阶段；Blinker 部分题从已知关系构造",
        88,
        611,
        1104,
        36,
        size_px=14.5,
        hex_color=COLORS["green"],
        line_spacing=1.12,
    )

    # 10 Workbench flow
    slide = add_page(
        presentation,
        number=10,
        kicker="现场流程",
        title="在线 16.7 秒，离线 1.4 秒，再退 6 题回放",
        subtitle="演示顺序固定，先展示证据，再展示兜底，不把回放说成现场新题",
        source="来源：阶段 4 浏览器验收；阶段 3 离线 B/C 合计 8/8",
        notes=(
            "演示分三级。在线模式展示轨迹、路径和原文。模型失败就原地切离线，"
            "同一道题重新提交，账本零新增。图谱或工作台也不可用时，再播六题回放，"
            "并明确说这是课前录制。"
        ),
    )
    column_xs = [64, 452, 840]
    column_width = 376
    for index, (heading, accent) in enumerate(
        [
            ("在线智能图谱查证", COLORS["green"]),
            ("离线只查证据", COLORS["blue"]),
            ("6 题录制回放", COLORS["gold"]),
        ]
    ):
        add_text(
            slide,
            f"{index + 1}",
            column_xs[index],
            174,
            28,
            25,
            size_px=13,
            bold=True,
            hex_color=accent,
        )
        add_text(
            slide,
            heading,
            column_xs[index] + 33,
            171,
            column_width - 33,
            28,
            size_px=18,
            bold=True,
            hex_color=COLORS["ink"],
        )
    add_picture_fit(slide, online_shot, column_xs[0], 210, column_width, 207)
    add_picture_fit(slide, offline_shot, column_xs[1], 210, column_width, 207)
    add_rect(
        slide,
        column_xs[2],
        210,
        column_width,
        207,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.04,
    )
    for index in range(6):
        row_index = index // 3
        column_index = index % 3
        center_x = column_xs[2] + 76 + column_index * 112
        center_y = 258 + row_index * 72
        add_rect(
            slide,
            center_x - 19,
            center_y - 19,
            38,
            38,
            fill=COLORS["gold_pale"],
            border=COLORS["gold"],
            shape_type=MSO_SHAPE.OVAL,
        )
        add_text(
            slide,
            str(index + 1),
            center_x - 17,
            center_y - 15,
            34,
            30,
            size_px=15,
            bold=True,
            hex_color=COLORS["gold"],
            align="center",
        )
    add_text(
        slide,
        "课前录制，明确标注",
        column_xs[2] + 54,
        375,
        268,
        24,
        size_px=14,
        hex_color=COLORS["muted"],
        align="center",
    )
    metrics = [
        ("16.681 秒", "3 步 / 2 轮工具\n8 条路径 / 8 条引文\n3 次新增模型调用"),
        ("1.423 秒", "0 次新增模型调用\n账本 SHA-256 不变\nB+C 离线 8/8"),
        ("6 题", "模型与图谱都不可用时\n仍能展示冻结案例\n不生成新结论"),
    ]
    for index, (headline, body) in enumerate(metrics):
        add_text(
            slide,
            headline,
            column_xs[index],
            436,
            column_width,
            42,
            size_px=28,
            bold=True,
            hex_color=COLORS["green"] if index == 0 else (
                COLORS["blue"] if index == 1 else COLORS["gold"]
            ),
        )
        add_text(
            slide,
            body,
            column_xs[index],
            484,
            column_width,
            92,
            size_px=14,
            hex_color=COLORS["muted"],
            line_spacing=1.28,
        )
    add_rect(
        slide,
        64,
        610,
        1152,
        52,
        fill=COLORS["white"],
        border=COLORS["line"],
        radius=0.08,
    )
    add_text(
        slide,
        "冻结范围外提问：0.212 秒友好拒答，不生成结论，也不新增模型调用",
        88,
        623,
        890,
        24,
        size_px=15,
        bold=True,
        hex_color=COLORS["red"],
    )
    add_text(
        slide,
        "教室设备、网络与投影仍待现场验收",
        918,
        623,
        270,
        24,
        size_px=12.5,
        hex_color=COLORS["muted"],
        align="right",
    )

    # 11 Conclusion, limitations, team
    slide = add_page(
        presentation,
        number=11,
        kicker="结论与责任边界",
        title="结论、剩余失分与 P1–P6 分工",
        subtitle="图谱把“答案”变成“可复核的证据链”，但不承诺每题都更快更准",
        source="来源：阶段 3 总控摘要与报告第 7.2 节",
        notes=(
            "结论讲四点。图谱的价值是关系导航和证据强弱，Agent 补齐单轮漏读，"
            "离线零调用是保底。剩余失分按五类列出，不隐藏。"
            "团队页只显示 P1 到 P6 的脱敏分工，P4 负责方案、采集、模型和本轮主讲。"
        ),
    )
    add_text(
        slide,
        "四条结论",
        64,
        180,
        300,
        31,
        size_px=22,
        bold=True,
    )
    conclusion_rows = [
        ("关系导航", "先找该看哪条证据，再决定是否继续读完整原文"),
        ("证据强度", "官方状态、GraphQL、Git、AST 与文本声称严格分层"),
        ("多步补齐", "单轮漏读的链路，可由 Agent 按需继续查"),
        ("离线兜底", "模型不可用时，仍能查冻结图谱和逐字原文"),
    ]
    for index, (heading, body) in enumerate(conclusion_rows):
        row_top = 224 + index * 75
        add_rect(
            slide,
            64,
            row_top,
            5,
            52,
            fill=COLORS["green"] if index < 2 else COLORS["blue"],
            border=None,
            radius=0,
            shape_type=MSO_SHAPE.RECTANGLE,
        )
        add_text(
            slide,
            heading,
            84,
            row_top - 2,
            118,
            27,
            size_px=16,
            bold=True,
            hex_color=COLORS["green"] if index < 2 else COLORS["blue"],
        )
        add_text(
            slide,
            body,
            204,
            row_top - 2,
            426,
            52,
            size_px=14.5,
            hex_color=COLORS["muted"],
            line_spacing=1.12,
        )
    add_text(
        slide,
        "剩余 5 类失分",
        706,
        180,
        430,
        31,
        size_px=22,
        bold=True,
    )
    limitation_rows = [
        ("B1", "口头结论与已引 Release 自相矛盾"),
        ("C2", "引用拟议代码，未引实际合并补丁"),
        ("A05/A07/A08", "均漏核 rc2 预发布边界"),
        ("BL6", "一处引用错配，主结论未变"),
        ("F2", "漏引提案正文，只引状态字段"),
    ]
    for index, (tag, body) in enumerate(limitation_rows):
        row_top = 224 + index * 61
        add_text(
            slide,
            tag,
            706,
            row_top,
            142,
            25,
            size_px=13.5,
            bold=True,
            hex_color=COLORS["red"],
        )
        add_text(
            slide,
            body,
            850,
            224 + index * 61,
            300,
            46,
            size_px=13.4,
            hex_color=COLORS["muted"],
            line_spacing=1.08,
        )

    add_text(
        slide,
        "团队分工（脱敏）",
        64,
        510,
        260,
        27,
        size_px=17,
        bold=True,
        hex_color=COLORS["muted"],
    )
    roles = [
        ("P1", "数据与集成", "来源冻结\n公共契约"),
        ("P2", "图谱与查询", "Neo4j\n关系路径"),
        ("P3", "代码与演化", "Git / AST\n版本关系"),
        ("P4", "方案、采集与模型", "架构与原型\n现场主讲"),
        ("P5", "原型与展示", "Streamlit\n证据展示"),
        ("P6", "参考与实验", "隔离测试\nA/B 评测"),
    ]
    for index, (role, heading, body) in enumerate(roles):
        cell_left = 64 + index * 192
        is_lead = role == "P4"
        add_rect(
            slide,
            cell_left,
            546,
            178,
            74,
            fill=COLORS["green_pale"] if is_lead else COLORS["white"],
            border=COLORS["green"] if is_lead else COLORS["line"],
            radius=0.08,
        )
        add_text(
            slide,
            role,
            cell_left + 10,
            552,
            38,
            22,
            size_px=12,
            bold=True,
            hex_color=COLORS["green"] if is_lead else COLORS["gray"],
        )
        add_text(
            slide,
            heading,
            cell_left + 47,
            550,
            122,
            22,
            size_px=13,
            bold=True,
            hex_color=COLORS["ink"],
        )
        add_text(
            slide,
            body,
            cell_left + 10,
            577,
            158,
            36,
            size_px=10.5,
            hex_color=COLORS["muted"],
            line_spacing=1.06,
        )
    add_text(
        slide,
        "成员信息与互评保持待填报或待组内确认",
        64,
        635,
        610,
        24,
        size_px=12,
        hex_color=COLORS["gray"],
    )

    # 12 Q&A
    slide = add_page(
        presentation,
        number=12,
        kicker="现场备查",
        title="现场接新题：先查证，再给结论",
        subtitle="老师临时出题时，按固定顺序操作，回答只越过证据允许的边界",
        source="来源：报告第 4.5、5.6、6、7 节",
        notes=(
            "最后一页是操作卡。先复述问题，确认仓库和时间范围。默认在线，失败就切离线。"
            "一定要打开一条原文或补丁。最后说清这段证据能证明什么，不能证明什么。"
            "右侧四句用于接最常见的追问。"
        ),
    )
    steps = [
        ("1", "复述范围", "确认仓库、时间标签、问的是讨论动机、实际改动还是正式版"),
        ("2", "选模式", "默认在线智能图谱查证，超时立即切只查证据"),
        ("3", "打开证据", "展开轨迹，点一条引文，再看关系路径或 Git 补丁"),
        ("4", "说明边界", "这句原文能证明什么，不能证明什么，缺哪一层就直说"),
    ]
    for index, (number, heading, body) in enumerate(steps):
        row_top = 186 + index * 104
        add_rect(
            slide,
            64,
            row_top,
            42,
            42,
            fill=COLORS["green"] if index < 3 else COLORS["gold"],
            border=None,
            shape_type=MSO_SHAPE.OVAL,
        )
        add_text(
            slide,
            number,
            64,
            row_top + 9,
            42,
            24,
            size_px=15,
            bold=True,
            hex_color=COLORS["white"],
            align="center",
        )
        add_text(
            slide,
            heading,
            126,
            row_top - 2,
            474,
            30,
            size_px=19,
            bold=True,
        )
        add_text(
            slide,
            body,
            126,
            row_top + 30,
            500,
            49,
            size_px=14.5,
            hex_color=COLORS["muted"],
            line_spacing=1.12,
        )

    add_rect(
        slide,
        690,
        174,
        526,
        456,
        fill=COLORS["dark"],
        border=None,
        radius=0.03,
    )
    add_text(
        slide,
        "四句可直接回答",
        718,
        194,
        470,
        31,
        size_px=22,
        bold=True,
        hex_color=COLORS["mint"],
    )
    quick_answers = [
        ("为什么改 Agent？", "单轮只能看固定窗口，Agent 可以沿关系继续查。"),
        ("55/57 算显著吗？", "不算。1 个内容净胜，1 个超时差异，19 个平局。"),
        ("无编号搜偏怎么办？", "保留首答，补编号另记为补充核对，不覆盖原记录。"),
        ("断网怎么办？", "先切离线，1.4 秒零调用。图谱也不可用时再播 6 题回放。"),
    ]
    for index, (question, answer) in enumerate(quick_answers):
        row_top = 250 + index * 87
        add_text(
            slide,
            question,
            718,
            row_top,
            464,
            26,
            size_px=15,
            bold=True,
            hex_color=COLORS["white"],
        )
        add_text(
            slide,
            answer,
            718,
            row_top + 29,
            464,
            42,
            size_px=13.2,
            hex_color=COLORS["mint"],
            line_spacing=1.1,
        )
    add_text(
        slide,
        "最后一句话：我们追求的不是“模型说得像”，而是每条结论都能被重新核对",
        64,
        620,
        930,
        27,
        size_px=16,
        bold=True,
        hex_color=COLORS["green"],
    )

    if len(presentation.slides) != 12:
        raise RuntimeError(f"期望 12 页，实际 {len(presentation.slides)} 页")
    output.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(output)
    if render_previews:
        render_pptx_previews(output)
    return output


def render_pptx_previews(pptx_path: Path) -> None:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    profile_dir = RENDER_DIR / "lo-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    command = [
        "soffice",
        f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
        "--headless",
        "--convert-to",
        "pdf",
        "--outdir",
        str(RENDER_DIR),
        str(pptx_path),
    ]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
    pdf_path = RENDER_DIR / f"{pptx_path.stem}.pdf"
    if not pdf_path.is_file():
        raise RuntimeError("LibreOffice 未生成预览 PDF")
    import fitz

    document = fitz.open(pdf_path)
    if document.page_count != 12:
        raise RuntimeError(f"预览 PDF 页数错误：{document.page_count}")
    for index, page in enumerate(document):
        zoom_x = 1280 / page.rect.width
        zoom_y = 720 / page.rect.height
        pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom_x, zoom_y), alpha=False)
        image = PILImage.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        image = image.resize((1280, 720), PILImage.Resampling.LANCZOS)
        image.save(PREVIEW_DIR / f"slide-{index + 1:02d}.png", optimize=True)
    document.close()


__all__ = ["build_deck", "render_pptx_previews"]
