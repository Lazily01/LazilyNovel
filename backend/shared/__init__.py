"""shared —— 主应用（app/）与分析引擎（analysis_engine/src）共用的数据底座。

为什么存在：
    引擎与主应用同进程协作，但引擎不允许 import app.*（否则双向循环依赖，
    见 docs/adr/ADR-0001-decouple-analysis-engine.md）。二者真正共用的只有
    「数据层」：配置、连接、ORM 模型、定价表。把它们下沉到本包，依赖变成
    两个单向：app → shared ← engine。

内容：
    - config   Settings + settings 单例（backend/.env 的唯一读取点）
    - database engine / SessionLocal / Base / get_db
    - models   双方共用的 ORM 表（users / stories / chapters / llm_endpoints
               / analyzer_* 21 张）
    - pricing  LLM 定价表（纯数据 + 纯函数）
    - bridge   主应用向引擎注入业务能力的唯一通道（解密 / 风格 / 模型配置）

规则：
    1. shared 内禁止 import app.*（CI 可用 grep 门禁）。
    2. 只放「数据与无业务逻辑的工具」；带业务语义的服务留在 app/services，
       引擎经 bridge 注入消费。
"""
