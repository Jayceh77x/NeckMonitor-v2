# 前端（C）

Vue 应用：个人视图（日/周报告 + AI 建议 + 追问）、群体视图（stretch）、演示页。

**先读**：`..\文档\华为ICT创新赛_接口契约.md` §3（REST 七接口）+ 统一响应包格式。
**接口没实现时先用契约里的 mock 数据，不要自己造字段。**

## 本目录规划

```
前端\
├─ README.md          本文件
├─ src\
│   ├─ views\         个人视图 / 群体视图
│   ├─ components\    图表、建议卡片
│   └─ api\           按契约封装的请求
├─ .env.example       VITE_API_BASE 等
└─ package.json
```

## 当前状态

W1：等契约冻结，先做页面骨架 + 假数据。
