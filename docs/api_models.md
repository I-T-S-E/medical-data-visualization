# 任务(6) 模型相关接口约定

> 提供给 ModelCenter.vue（任务3）与 Pred.vue 维护同学。
> 统一响应：`{message, code, data}`；错误：`{message:"error", code, data:{error}}`。
>
> **两组路径**：
> - `/api/v1/*`：devServer 直接代理到 5000（预测接口）
> - 根路径 `/models/*`、`/data/monitor`：经 `/api` rewrite 代理（ModelCenter 已按此实现）

## 1. 多模型预测

### POST `/api/v1/predict`

```json
// 请求
{ "content": "发热、咳嗽、咽痛", "model": "textcnn" }
// model 可选：bert | textcnn | baseline | ensemble；省略 = 线上默认模型
```

```json
// 成功 data
{
  "disease": "感冒",
  "confidence": 0.61,
  "probabilities": [ {"disease": "感冒", "prob": 0.61}, {"disease": "胃炎", "prob": 0.10} ],
  "model": "textcnn",
  "advice": "AI分析认为..."
}
```

### GET `/api/v1/predict/models`

```json
// data
{ "models": ["baseline","bert","ensemble","textcnn"], "default": "textcnn" }
```

## 2. 模型中心（ModelCenter.vue 实际调用）

### GET `/models/overview`（前端 `fetchModelOverview`）

```json
// data 关键字段
{
  "modelName": "random_forest",
  "modelStatus": { "version": "...", "accuracy": 0.83, "trainedAt": "..." },
  "onlineId": 1,
  "activeId": 1,
  "active": { "id": 1, "metrics": { "accuracy": 0.98, "macroF1": 0.86, "labels": [], "confusionMatrix": [], "perClass": [] } },
  "versions": [
    { "id": 3, "modelName": "textcnn", "version": "v20261124-112552", "isOnline": true,
      "accuracy": 0.9841, "macroF1": 0.8645, "trainedAt": "2026-11-24 11:26:43" }
  ],
  "trend": [ "...同 versions，倒序..." ],
  "artifacts": { "dir": "spiders/models", "ready": true, "files": [] }
}
```

> 任务(6) 起 `versions` 列出**全部模型**（textcnn / random_forest / baseline…），用于指标对比。

### POST `/models/evaluate`（前端 `evaluateModel`）

body 可选 `{ "sampleLimit": 10000 }` → 离线评估 RandomForest 并写库，返回版本详情。

### GET `/models/versions/{id}`（前端 `fetchModelVersion`）

版本详情：`{ id, modelName, version, isOnline, accuracy, macroF1, metrics: { labels, confusionMatrix, perClass, ... } }`

### POST `/models/versions/{id}/online`（前端 `setOnlineModel`）

body `{}` → `data: {id, modelName, isOnline: true}`（**全表仅一条** is_online=1，预测默认模型随之切换）

### POST `/models/retrain`【任务(6) 新增，前端可选接入】

```json
// 请求
{ "model": "textcnn" }   // textcnn | baseline | bert，默认 textcnn
// 响应 data
{
  "results": { "textcnn": {"status": "success", "version": "v...", "versionId": 5} },
  "autoOnline": {
    "id": 5, "reason": "f1>+1%",
    "challengerF1": 0.9, "championF1": 0.86, "isOnline": true
  }
  // Champion/Challenger：macroF1 比线上高 1% 才自动上线；
  // 否则 reason=not-good-enough 且不切换
}
```

> 重训练同步执行，TextCNN 约十几秒~几分钟，前端需 loading。
> 训练完成后 WS 广播 `model.trained`（见 §4）。

## 3. 旧接口兼容（Pred.vue / submitModel）

### POST `/submitModel`（不变，仅新增字段）

```json
// 请求
{ "content": "症状描述" }
// data —— 旧字段全部保留
{
  "resultData": "感冒",
  "confidence": 0.61,
  "advice": "...",
  "similarCases": [ {"disease","age","gender","visitTime","similarity","symptoms"} ],
  // 新增
  "probabilities": [ {"disease": "感冒", "prob": 0.61} ],
  "model": "bert"        // BERT 不可用时自动降级，值为实际使用的模型
}
```

## 4. WebSocket 事件（可选接入）

训练完成向 `/ws/data` 广播：

```json
event: "model.trained"
payload: { "modelName": "textcnn", "version": "v...", "versionId": 5, "trainedAt": "..." }
```

ModelCenter 订阅后可自动刷新模型列表（参考 Index.vue 对 `data.updated` 的用法）。

## 5. 数据库

`model_versions` / `model_metrics` 表 DDL：`db/migrations/003_model_registry.sql`（幂等；repository `ensure_tables()` 也会兜底建表）。
