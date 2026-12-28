"""统一领域仓储层（Bounded Context Repositories）。

所有跨服务高频写入的核心表必须经由本包下的单一归属仓储执行，杜绝散落裸 SQL 破坏限界上下文。
"""
