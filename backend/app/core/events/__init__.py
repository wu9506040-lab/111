"""M2 事件时间治理内核层（纯函数为主，不依赖 FastAPI / 数据库驱动）。

权威源：施工图纸 §9.1–§9.5；时间口径复用 core/temporal/knowledge_time.py，不另立等价定义。
"""

from __future__ import annotations
