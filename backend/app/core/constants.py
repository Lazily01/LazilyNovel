"""全局常量（避免多模块散落魔法值）。"""
from __future__ import annotations

# 单用户模式的固定用户 ID：本地部署免登录时，所有资源挂在这个用户下。
# 多用户化后 get_current_user 走真实鉴权，此常量仅作兜底（task 元数据缺省等）。
SINGLE_USER_ID: int = 1
