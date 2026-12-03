"""S-PIPE-T08：状态卡与全链路可追溯模块。

只导出 ``router`` 和 service 的公开能力；不注册 main.py（由主理人统一装配）。
状态卡是客户主动查询源：系统不推送、不弹窗、不占决策位。
"""

from backend.app.services.pipeline.trace.api import router

__all__ = ["router"]
