# paper2deck-academic — submission

## 好任务：论文到学术 PPT 的“结构重写”问题

论文是连续的叙述，学术 PPT 是页级的离散表达。真实科研流程里，最常见的
失败不是“生成不出幻灯片”，而是生成了一份看着像 PPT、却进不了汇报流程的
产物：段落按顺序贴进页面、主线丢失；图表编号与正文引用错位；数字和单位
在搬运中被改写；长句溢出页面；模板的标题/页脚/配色被覆盖；备注缺失或只是
复述页面文字；换一台机器打开字体被替换、版面崩坏。

这道题要求把“论文内容 → 可讲、可核验、可编辑的学术 PPT”这一段做好，而不是
做论文精读结论或科研绘图美化。它的真实价值在于：让 Agent 产出的 deck 能被
导师、合作者或会议听众**按页复核**，也能被下一位作者**继续编辑**。

## 好作品：一个可加载、可运行、可复核的 Skill

`paper2deck-academic` 是一个纯文本 Skill。首版（attempt 161973）在平台得到
**74/100**，低于同题公开样本（100 条）的最低值 76；V2（attempt 164272）改为
两段式 LLM 规划、起始 deck 编辑模式与严格契约后得到 **76.33/100**。V3
修复模板保真（标题/副标题/正文字体/颜色/对齐/垂直锚点和正文占位符几何不被
强制覆盖；只有视觉页为了给图表让位才缩小正文栏）。V4 继续补充证据语义：
`quote_bbox`（PDF 文本块坐标）、`figure_bbox`、`support_type` 统计、
数字 `unit_verified` 与 `sources_with_bbox` 覆盖汇总，让证据映射从“有来源”
进一步变成“可判断强弱与定位”。当前 V5 增加 **tesseract OCR 兜底**：正常文本
抽取失败或文本过少的扫描 PDF 会尝试逐页 OCR（`chi_sim+eng`/`eng`），并在
`paper.warnings` / `run_report` 明确标注 OCR 可能带来的识别误差；无 OCR 工具时
仍按原逻辑诚实失败，不补造内容。

核心入口仍为两段式：

```bash
# 1) 抽取证据 + 生成规划 brief / worksheet
python /skills/weekly-skill/scripts/paper2deck.py \
  --stage extract --input /input --output /app/output
# 2) Agent 用一次 LLM 调用重写 /app/output/plan.json 的 claim/bullets/notes
# 3) 构建、渲染、验收
python /skills/weekly-skill/scripts/paper2deck.py \
  --stage build --input /input --output /app/output \
  --plan /app/output/plan.json
```

它做四件事：

1. **读题与发现**：从 `/input/case.json` 取 paper/template/starting deck、
   听众、时长、页数上限和原始 `output_contract`；没有 `case.json` 时按文件
   类型和布局数量自动发现。
2. **证据化抽取**：从 PDF/DOCX/TEX/文本中抽取章节、图表标题、页级引文、
   数字索引；图表按 caption 区域裁成证据图。抽取层按 PyMuPDF → Poppler →
   pypdf 降级，缺工具时如实记录限制，不补造内容。
3. **页级规划与构建**：`--stage extract` 输出 `paper_digest.json`、
   `plan_request.json`（约束 + 唯一允许的证据目录）和 `plan_worksheet.md`；
   Agent 用一次 LLM 调用把 draft 改写成 claim-first 的 `plan.json`，脚本只做
   校验、模板、渲染和证据；规则 planner 保留为 `auto_fallback`。
   构建时保留 master、主题、页脚、logo、页码；没有模板时使用干净的 16:9
   学术主题；有 `starting_deck` 时进入 `edit` 模式，保留页数、页序、页面角色
   和样张图形，按角色映射填充，不再只保留封面重建。
4. **渲染与验收**：LibreOffice（Windows 下可用 PowerPoint COM）导出 PDF，
   再导出 PNG 和 contact sheet；检查页数、标题、备注、占位符、数字可追溯性、
   图形边界、字体嵌入和 contract 文件，写出 `result.json`、`evidence_map.json`、
   `validation.json`、`render_report.json`、`run_report.md`。

关键设计：

- **页级证据映射**：每页的 claim、bullet、figure/table、number 都能回到 PDF
  的具体页码和原句；`evidence_map.json` 记录 `slide_id`/`claim_id`/
  `source_file`/`source_page`/`quote`/`figure_bbox`/`support_type` 等独立审计
  字段。
- **数字保真**：页面上每个数字都会在论文数字索引/页文本中回查；查不到就
  标为 unverified，不静默改写单位或数值。
- **模板约束**：按 placeholder 类型选 layout；显式写 `left/top/width/height`，
  避免继承 `<a:off>/<a:ext>` 导致的零宽文本框；保留模板页脚/logo；starting
  deck 用角色匹配（title/background/method/setup/results/discussion/conclusion）
  编辑原页，溢出内容优先使用未使用的 generic/backup 页，不抢占稀缺方法/结果页。
- **输出契约**：支持 `files`/`fields` 以及 JSON Schema 的 `required`/
  `properties`/`items`/`enum`/`allOf`/`anyOf`/`oneOf`/本地 `$ref`；按精确路径
  检查类型、占位值、空容器、文件存在性，不再用 basename 回退或递归猜测。
- **备注与页面分离**：备注写“过渡 / 证据解释 / 限定 / 下一页”，引用来源页
  原句而不是复述 bullet。
- **诚实降级**：加密/扫描 PDF、无渲染器、模板损坏、页数上限过小都有明确的
  `partial`/`failed` 状态和 `uncertainty`，不伪造软件状态或科学数据。

如果 Agent 没有时间写 plan，`--stage auto` 仍会产出完整 deck，并在
`result.json.plan_source` 标为 `auto_fallback`；它不会为了好看而编造论文没有的
结论，但不应作为质量优先路径。

## 好效果：本地可复现的对照与验收

平台正式 3 个案例是隐藏的，本作品不在提交材料里伪造它们的分数。下面是
**本地合成/回归案例**的实测记录（不是官方 benchmark）：

| 本地案例 | 结果 |
|---|---|
| 英文 arXiv PDF（Attention Is All You Need，12 页上限） | 12 页可编辑 PPTX；PDF 12 页；12 张 PNG；evidence errors 0；validation pass |
| 模板 + starting deck（10 页固定骨架，样例文本清理） | 10 页；页数/页序/样张图形保留；SAMPLE 文本未泄漏；角色映射报告写入 template_report；validation pass |
| 固定 10 页骨架 + 角色映射 | 精确角色（title/background/question/method/method-detail/setup/results/limitations/conclusion）优先落到原页；contributions/references 等溢出内容落到未使用的 discussion 页；不删页 |
| 仅模板（无 starting deck） | 8 页；模板 layouts/size 保留；validation pass |
| 模板字体/对齐/正文占位符几何保真 | 模板标题居中/字体颜色不被覆盖；无图页正文宽度保持模板值；validation pass |
| JSON Schema 输出契约（required/properties/items） | 8 页；schema 校验 pass；evidence_summary/slide_plan 等字段落位 |
| 两段式 extract → 手改 plan → build | 8 页；plan_source=custom_or_llm；validation pass |
| 证据语义汇总 | direct 47 条、context_only 2 条；数字 unit_verified 全通过；evidence errors 0 |
| 中文 Markdown 论文（10 页上限） | 10 页；中文标题/备注/字体；数字 86.4% 可追溯；validation pass |
| DOCX 论文 | 8 页；validation pass |
| LaTeX 源文件 | 8 页；validation pass |
| 空白 PDF（故意失败路径） | status failed；一页解释 deck；不编造内容 |

这些数字只说明“流水线在本地能跑通、能验包”，不是平台评分。正式效果以平台
固定 3 案例、基础 Agent/Skill Agent 对照和隐藏白板为准。

与“基础 Agent 直接生成 PPT”的对照协议（可复跑）：

同一篇论文、同一模板、同一软件版本、同一页数上限，分别运行基础 Agent 和
加载本 Skill 的 Agent；比较：

1. 页级正确性：图表编号、数字/单位、方法名是否与论文一致；
2. 主线完整性：问题、方法、证据、局限、结论是否齐全；
3. 证据可核验性：每页是否有 page/figure/table 定位；
4. 版面合规：是否保留模板 master/页脚、是否溢出、是否能打开/播放/编辑；
5. 端到端耗时与人工修改页数。

本 Skill 的预期优势是 3/4/5 项：确定性流水线把“找证据、回查数字、按模板
编辑/排版、导出验收”变成可复核步骤，减少基础 Agent 常见的图表错位、数字改写、
模板覆盖和导出崩版；叙事由 Agent 的一次 LLM 规划完成，避免规则截句与
“标签式标题”。首版 74 分的三个缺口已按评审意见改为上述三项，V2 的新分数以
平台实际评分为准，本文件不声称已完成提分。

## 资源与可复用性

- `scripts/`：可独立运行的 Python 流水线；`p2d/` 按 case/extract/plan/deck/
  render/evidence/validate/contract 分层。
- `references/`：plan schema、evidence schema、模板指南、失败模式、验收清单。
- `examples/`：合成演示论文、case、reviewed plan；明确标注“非真实科研结果”。
- `SKILL.md`：Agent 加载后可直接照做的两段式路径（extract → LLM plan →
  build）、异常处理和边界说明。

所有提交文件均为 UTF-8 文本；无二进制、无凭证、无正式测试答案。

## GitHub

<https://github.com/rentianqi666/paper2deck-academic>
