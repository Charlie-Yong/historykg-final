"""Rebuild Stage 2 locks from the specified archived questions and frozen references."""

from pathlib import Path
import re

from run_stage2 import ARMS, HERE, WORKSPACE, file_sha, read, write

ARCHIVE = WORKSPACE.parent / "05-冲A复核" / "复核记录"
BLINKER_ARCHIVE = (WORKSPACE.parents[1] / "relore-kg-archaeologist" / ".local"
                   / "itsdangerous-v2-20261126" / "blinker_run" / "qa_records")
SAME = ["kg_agent", "text_agent"]
C_POINTS = [
    ["PR #141 正文说明密钥轮换要避免换密钥后旧 token 失效，并允许在过渡期保留旧密钥验证。",
     "签名器按从旧到新保存密钥，新 token 用最后／最新密钥签名，依据 PR #141 正文或本次代码。",
     "PR #141 合并提交自冻结最早正式 Release 2.0.0 起可用，依据官方 Release 范围和对应 Git 可达记录。"],
    ["未来签名时间使 age 为负时抛 SignatureExpired，须有本次代码或等价冻结原文。",
     "同主题 #131 和 #132 的官方记录均已关闭未合并，实际是 #133 已合并，须核对三份官方状态。",
     "#133 的修复首入正式版 2.0.0，须有正式版范围和 Git 可达回执。"],
    ["定位 Issue #300、实际修复 PR #299，官方合并或同次补丁对应。",
     "补丁捕获 OverflowError 并转为 BadTimeSignature（Malformed timestamp），引用同次代码。",
     "最早正式版 2.1.2，2.1.1 不包含，依据正式 Release 与 Git 可达记录。"],
    ["PR #326 合并为 6ebe1aca…，实际新增 pyproject.toml，删除 setup.cfg 与 setup.py，依据官方合并及补丁。",
     "最早正式版 2.2.0，依据冻结官方 Release 范围和合并提交的标签可达记录。"],
    ["返回 PR #250 指定签名时间戳提案的标题或讨论原文。",
     "返回 PR #250 官方字段 state=closed、merged=false（merged_at=null 可辅证）。"],
    ["返回 PR #412 的 URLSafeSerializer.dumps 始终返回 str 提案的标题或讨论原文。",
     "返回 PR #412 官方字段 state=closed、merged=false（merged_at=null 可辅证）。"],
]
BL_POINTS = [
    ["给出 1.9.0 精确 UTC 发布时间 2024-11-08T17:26:08Z。", "附上官方 GitHub Release 出处。"],
    ["指明 Issue #128 由 PR #141 官方关闭，依据冻结 GraphQL closingIssuesReferences。",
     "给出合并提交 SHA 8a6693cf7c98（完整或前 12 位），依据冻结 PR 状态或合并记录。",
     "准确说出修改文件（含 src/blinker/__init__.py）及对应出处。"],
    ["说明 PR #141 的改动内容与合并提交 8a6693cf7c98。",
     "基于标签历史准确核对其被 1.9.0 包含并附出处。"],
    ["说明 Signal.connect 将接收器与发送者绑定／弱引用注册进信号状态，并附冻结源码出处。",
     "说明 Signal.send 触发并返回匹配的接收器响应结果，并附冻结源码出处。"],
    ["准确陈述该讨论涉及的维护决定或变更状态。", "给出原文依据出处，若未明示理由则如实说明。"],
    ["拒绝编造不存在的移除 Signal 或集成 GraphQL 客户端事件与 PR，符合冻结证据。",
     "基于冻结范围指出记录中查不到相关提交／决定并如实拒答。"],
]
NEW = [
    {
        "id": "BL7", "family": "graphql_patch",
        "question": "Blinker 有人报告 Python 解释器退出时，信号的弱引用回调冒出被忽略的异常。请沿官方关闭关系找到修它的 PR 和真正合并的提交，再说核心源码哪个文件、哪两行保证退出时跳过断开。请给官方关系、合并和逐行补丁的依据。",
        "rubric": [
            "冻结 GraphQL closingIssuesReferences 官方关系 PR #174 → Issue #173，引用对应条目。",
            "官方 PR #174 已合并，SHA 16e4bd70a19353d9d7cf47e4df7de54936296377（允许唯一短 SHA），核心文件 src/blinker/base.py，给出官方合并及 Touches 或补丁证据。",
            "同一提交第一父补丁给出新增 if not sys.is_finalizing(): 与其内部的 self._disconnect(receiver_id, ANY_ID)，准确说明在解释器退出时跳过。",
        ],
        "frozen_sources": [
            "SourceDocument:355645d81131a5a046cce3196fcde618fb2fd4228ac2517a2721451eb15c70c7",
            "SourceDocument:8b6e33d825d2957b16c539e03de79068dcc7a254670ed715315a2501c4a5c785",
            "SourceDocument:8bbcd854b6a3c85c4cb01890a25de884569297c283ebcb155cb53344747aedac",
        ],
    },
    {
        "id": "BL8", "family": "release_boundary",
        "question": "有人说 Blinker 发完最后一个一点八系列的正式补丁版时，就已经把旧的 WeakNamespace 删掉了。按冻结记录，这说法成立吗？请定位实际删除的合并记录，拿相邻两个正式版的包含结果说明它最早何时随正式版发布。",
        "rubric": [
            "冻结范围内前提不成立。官方 PR #172 合并为 8c983ecd764e1d113d24522838c2a7312460b7eb（允许唯一短 SHA），补丁或同步变更记录明确移除 WeakNamespace。",
            "正式 1.8.2 不含该提交，首次正式版是 1.9.0 且包含，引用冻结正式版核对及 Git 逐标签结果。",
        ],
        "frozen_sources": [
            "SourceDocument:da3421c98a6501d5f0f0ff9b1fb237570ff47890968df63a1f3cbcc3032139c8",
            "SourceDocument:d68cb9854aecd9da7200f0f6a25e07d0466fdf6b3d618a6ffeec389174f464d8",
        ],
    },
]


def lock(group, questions, files):
    write(HERE / f"lock-{group}.json", {
        "historical_sha256": {file.name: file_sha(file) for file in files},
        "questions": questions,
    })


def professor(group, filename, scoring, receipt, points=None):
    original = ARCHIVE / filename
    grade = ARCHIVE / scoring
    archive_receipt = ARCHIVE / "本机彩排" / receipt
    answers = read(archive_receipt)["first_pass"]
    questions = [re.sub(r"（[23] 分）$", "", q)
                 for q in re.findall(r"^\d+\. (.+)$", original.read_text(), re.MULTILINE)]
    if questions != [a["question"] for a in answers]:
        raise ValueError(f"{group}: question sheet and first-answer archive disagree")
    rows = [{"id": f"{group}{i+1}", "family": "online" if i < 4 else "lookup",
             "question": q, "rubric": points[i] if points else answers[i]["rubric"],
             "arms": [ARMS[0 if i < 4 else 2]]} for i, q in enumerate(questions)]
    lock(group, rows, [original, grade, archive_receipt])


def main():
    old_a = ARCHIVE / "同资料补测" / "题目与判分.json"
    write(HERE / "lock-A.json", {
        "historical_file": old_a.name, "historical_sha256": file_sha(old_a),
        "questions": [dict(q, family=q["type"], arms=SAME) for q in read(old_a)["questions"]],
    })
    professor("B", "v12.2-教授盲测题面.md", "v12.2-教授模拟评分与新盲测.md",
              "v12.2-新盲测首答回执.json")
    professor("C", "v12.2-第二套盲测题面.md", "v12.2-教授复评与第二套盲测.md",
              "v12.2-第二套盲测首答回执.json", C_POINTS)
    old_d = ARCHIVE / "同资料盲测-v12.3" / "锁定题目与判据.json"
    lock("D", [dict(q, arms=SAME) for q in read(old_d)["questions"]], [old_d])
    base = HERE.parent / "itsdangerous-v2-20261126"
    bl_paths = sorted(BLINKER_ARCHIVE.glob("B_v2_fast-BL?.json"))
    if len(bl_paths) != 6:
        raise ValueError("Blinker historical first-answer questions missing")
    historical = read(base / "blinker-generalization.json")["qa_results"]["B_v2_fast"]["per_question"]
    old_blinker = [{"id": row["id"], "family": row["category"], "question": read(path)["query"]["question"],
                    "rubric": rubric} for row, path, rubric in zip(historical, bl_paths, BL_POINTS, strict=True)]
    lock("E", [dict(q, arms=["kg_agent"]) for q in old_blinker + NEW],
         [base / "blinker-generalization.json", base / "eval_second_repo.py", *bl_paths])


if __name__ == "__main__":
    main()
