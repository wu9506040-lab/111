# 企业级总知识库 ↔ 智造计划智能体平台 对接契约（HTTP REST / MCP 双协议）

> **目的**：供企业知识库开发同事参考。只要实现 **方案 A（HTTP REST API）** 或 **方案 B（MCP Server）** 中的任意一种，本平台即可在前端一键切换协议完成无缝接入，无需改任何代码。

---

## 1. 标准文档数据结构（双方统一）

```json
{
  "doc_id": "EKB-DOC-2026-001",
  "title": "2026正式版：华东厂过敏原转产与L4礼盒线工艺规范 v3",
  "domain": "生产工艺",
  "status": "published",
  "authority_level": "L1",
  "updated_at": "2026-12-01",
  "source_channel": "MES文档库",
  "source_url": "https://kb.company.local/docs/EKB-DOC-2026-001",
  "content": "文档正文或切片内容..."
}
```

- **`status` 枚举**：`published`（正式发布）| `draft`（草稿，本平台自动拦截）| `archived` / `deleted`（作废删除，本平台自动清理旧切片防幽灵规则）
- **`authority_level` 权威度**：`L1` 正式红头/SOP > `L2` 客户正式协议 > `L3` 会议纪要 > `L4` 群聊记录

---

## 2. 方案 A：标准 HTTP REST API 契约

### 接口 1：带过滤与权限透传的联邦检索（冷知识兜底）
- **请求**：`POST {endpoint_url}/search`
- **Header**：`Authorization: Bearer <token>`
- **Body**：
```json
{
  "query": "山姆春节延迟交付违约金条款",
  "top_k": 10,
  "filters": {
    "domains": ["供应链", "生产工艺", "计划PMC", "质量SOP", "采购", "销售促销"],
    "status": "published",
    "user_role": "需求计划员"
  },
  "user_role": "需求计划员"
}
```
- **响应**：`{ "chunks": [ { "doc_id": "...", "title": "...", "domain": "...", "status": "published", "authority_level": "L2", "score": 0.86, "updated_at": "2026-11-28", "source_url": "...", "content": "..." } ] }`

### 接口 2：增量文档变更拉取（热规则自动蒸馏）
- **请求**：`GET {endpoint_url}/changes?since={last_cursor}&domains=供应链,生产工艺,计划PMC`
- **响应**：`{ "items": [ ...标准文档列表... ], "next_cursor": "2026-12-09T16:30:00" }`

---

## 3. 方案 B：标准 MCP Server 契约（JSON-RPC 2.0 over HTTP）

如果企业知识库直接以 **MCP Server** 形式交付，只需暴露以下两个标准 MCP Tool（方法名均可在我们后台配置修改）：

1. **`kb_search`**
   - 入参：`{ "query": "...", "top_k": 10, "filters": {...}, "user_role": "..." }`
   - 返回：`structuredContent` 或 `content[0].text`（JSON 字符串，结构同上 `chunks`）
2. **`kb_list_changes`**
   - 入参：`{ "since": "...", "domains": [...], "limit": 50 }`
   - 返回：`{ "items": [...], "next_cursor": "..." }`

---

## 4. 本平台侧四道防线保障（同事库哪怕很杂也绝不污染排产）

1. **AI 安检门分类器**：自动丢弃 HR/行政/财务/报销/草稿/低权群聊，即使上游没打好标签也能拦截 95% 噪音；
2. **冷热分流**：热规则增量蒸馏为待审核规则草案（日常排产只读本地精炼库，零延迟零噪音）；冷知识按需联邦兜底；
3. **权威度 × 时间衰减重排 + 冲突检测**：自动降低老旧文档权重，新旧规则冲突自动推给计划主管仲裁；
4. **RBAC 角色透传**：联邦检索始终携带当前登录用户角色，杜绝越权查密。
