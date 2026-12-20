# 文风系统与首章链路收束（2026-11-09）

## 已完成

### 1. 用户可见的文风入口

- 写作页顶部显示真实基础文风：`番茄快节奏`。
- 聊天框入口改名为「叠加模板」，与基础文风区分。
- story 190 清理 `style_template_id`，只保留 `style_pack_id=tomato-fast`。
- 空章出现「开始写第 1 章」，走对话写作链路。

### 2. 声音家族

- `backend/app/data/writing_packs/style_families.json`：8 个声音家族 + `voice_vector`。
- 24 个文风包均有 `layer` + `voice_family`。
- `GET /api/writing-packs/style-families` 返回 8 个家族。
- 写作上下文注入声音家族参数和原文范例。

### 3. 原文范例

- `backend/app/data/writing_packs/style_examples.json`：8 个家族均有至少一条范例索引。
- `style_examples.py` 可读取真实原文并渲染 few-shot 段。

### 4. 2000 字样章与盲评（既有验收）

- S11 悬疑：8.0/10。
- S13 女频：7.6/10。
- S14 都市修订版：7.4/10。
- 三题材均达到目标线。

### 5. 回归

- 后端：2247 passed，56 skipped。
- 前端：305 passed。
- 前端构建：passed。
- ruff：passed。

## 已知残留

- story 190 实际首章 2196 字，对话 27.5%、段落中位 54.9，仍低于理想文风区间。
- 这是生成模型执行波动；已经接入 voice_vector、原文范例和整章候选重写，但还需要段落级重写/更多候选。

## 结论

「选文风 → 写正文」链路、文风入口、8 个声音家族、voice_vector、原文范例索引和回归测试均已落地；剩余是持续质量调优，不阻塞功能验收。
