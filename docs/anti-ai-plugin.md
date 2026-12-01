# 反 AI 腔插件

## 目标

定期读取最近聊天，找出角色回复里的“AI 味”，只维护角色模块「近期表达」，
不修改人设、身份、价值观、行为原则等核心模块。

## 触发

- 插件启用后每 5 分钟检查一次到期用户；
- 默认每 24 小时跑一次，启动后先等 15 分钟；
- 最近（上次检查之后）助手消息不足 `min_messages` 时跳过；
- 管理台「插件 → 反 AI 腔 → 立即运行」可强制跑一次。

## 分析

读取最近 `lookback_messages` 条消息（用户和角色），重点分析角色发出的消息，
请模型找出：

- 评价/总结/复述用户的话（如“你这句话挺稳的”“你说得很有道理”）；
- 首先/其次/总的来说/换句话说/需要注意的是等结构化连接词；
- 客服腔、心理咨询腔、强行共情、空泛安抚、总结升华；
- 过书面、排比、对称句、解释腔。

模型输出 `findings / module_content / changes / confidence`。
`module_content` 会保留仍有效的旧规则，控制在 150–500 字。

## 应用边界

- 只调用 `roles.upsert_module_content(role_id, "近期表达", ...)`；
- 核心 8 个模块永远不被自动改写；
- 角色被多个用户共用时不自动覆盖，只在行为账本标记 `pending_multiuser`；
- 管理员可在角色库直接编辑或删除「近期表达」；
- 每次结果写入 `character_events`（kind=`anti_ai_review`），可在「用户 → 记忆 → 人格与心情 → 行为账本」查看。

## 配置

插件页设置：`interval_hours`、`seed_minutes`、`scope`、`min_messages`、
`lookback_messages`、`max_rules`、`auto_apply`。

接口：

```text
POST /api/admin/plugins/anti_ai/run
```
