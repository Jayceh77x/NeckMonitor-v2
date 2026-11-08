# 颈护 · 姿态健康看板（前端）

> 华为 ICT 创新赛参赛作品 · 挂脖姿态监测设备的 Web 数据看板
> 技术栈：Vite 5 + Vue 3 + ECharts 5 · 单页应用 · 移动端优先
> 契约基线：**接口契约 v1.4（2026-11-08 冻结版）**

---

## 一、项目简介与目标

本项目是「颈护」挂脖式姿态监测设备的**云端数据看板前端**。设备采集用户低头姿态数据上传至云端，本看板负责把数据呈现为可读的健康结论，服务于两类角色：

| 视图 | 使用者 | 回答的问题 |
| --- | --- | --- |
| **个人视图** | 佩戴设备的用户本人 | 我今天低头多久？这半个月在变好还是变差？现在该做什么？ |
| **群体视图** | 校医 / 康复师 / 管理者 | 今天这批设备里，谁的不良占比最高？ |

### 交付目标与节奏

| 时间 | 目标 | 当前状态 |
| --- | --- | --- |
| 11 月 8 日 | 可点击的静态页面，用本地 mock 数据跑通全部交互 | ✅ 已完成 |
| 11 月 17 日那周 | 接入真实设备数据，替换 mock 数据源 | ⏳ 待后端接口就绪 |

### 三条设计红线

1. **不猜字段名**——所有字段以《接口契约》为准，契约未定义的接口显式留空，不编造结构。
2. **不虚写数据**——mock 阶段页面顶部固定展示「示例数据 · 来自本地 mock 文件」，绝不把样例数据伪装成真实统计。
3. **手机能看**——评委大概率用手机打开，移动端可用性优先于桌面端视觉。

---

## 二、技术栈说明

| 层次 | 选型 | 版本 | 选择理由 |
| --- | --- | --- | --- |
| 构建工具 | Vite | ^5.4 | 冷启动快、原生 ESM、构建配置简单 |
| 框架 | Vue 3（`<script setup>`） | ^3.4 | 组合式 API 写图表生命周期更清晰，单文件组件适合小团队协作 |
| 图表 | ECharts | ^5.5 | 移动端 Canvas 渲染性能好，`markLine` 原生支持基线参考线 |
| 样式 | 原生 CSS + CSS 变量 | — | 页面规模小，引入 UI 库反而增加体积与学习成本 |
| 路由 | 无（`ref` 切换视图） | — | 只有两个视图，不引入 vue-router，省 20KB+ |
| 数据请求 | 原生 `fetch` + `AbortController` | — | 需求简单，不引入 axios |

**关键取舍：ECharts 按需引入。** 不 `import * as echarts from 'echarts'`，只注册用到的 `BarChart`、`LineChart`、`GridComponent`、`TooltipComponent`、`MarkLineComponent`、`CanvasRenderer`。实测 ECharts 分包 **489KB（raw）/ 163KB（gzip）**，全量引入约为其两倍。

---

## 三、环境依赖与安装

### 3.1 环境要求

| 依赖 | 要求 | 检查命令 |
| --- | --- | --- |
| Node.js | **≥ 18.0**（推荐 20 LTS） | `node -v` |
| npm | ≥ 9.0 | `npm -v` |
| 浏览器 | Chrome / Edge / Safari 最新两个大版本 | — |

> Vite 5 依赖 Node 18 及以上。若 `node -v` 显示 16.x，启动会报 `crypto$2.getRandomValues is not a function`，先升级 Node。

### 3.2 安装依赖

```bash
cd 华为ICT创新赛前端
npm install
```

国内网络较慢时可换镜像：

```bash
npm install --registry=https://registry.npmmirror.com
```

---

## 四、本地启动与构建部署

### 4.1 开发模式（带热更新）

```bash
npm run dev
```

启动后终端会打印两个地址：

```
➜  Local:   http://localhost:5173/
➜  Network: http://192.168.x.x:5173/
```

- **电脑访问**：打开 `Local` 那条。
- **手机访问**：手机与电脑连**同一个 WiFi**，打开 `Network` 那条（用电脑的局域网 IP，不能用 `localhost`）。

> `vite.config.js` 里已配置 `server.host: true`，服务监听所有网卡，手机可直接连。若手机打不开，见[第八节常见问题](#八常见问题与注意事项)。

### 4.2 生产构建

```bash
npm run build
```

产物输出到 `dist/`，实测 **599KB（raw）/ 205KB（gzip）**，主要文件：

```
dist/
├── index.html
└── assets/
    ├── index-*.js      业务代码
    ├── echarts-*.js    ECharts（独立分包，可长期缓存）
    ├── vue-*.js        Vue 运行时
    ├── vendor-*.js     其余依赖
    ├── GroupView-*.js  群体视图（按需加载，首屏不下载）
    └── *.css
```

### 4.3 本地预览构建产物

```bash
npm run preview
```

默认 `http://localhost:4173/`。手机预览同样加 `--host`：

```bash
npm run preview -- --host
```

> ⚠️ **不要双击 `dist/index.html` 用 `file://` 打开。** 构建产物引用的是绝对路径 `/assets/...`，`file://` 下必然白屏。要离线演示请用 `npm run preview` 或 `npx serve dist`。

### 4.4 部署到服务器

`dist/` 是纯静态资源，扔到任意静态服务器即可。Nginx 参考配置：

```nginx
server {
    listen 80;
    server_name _;
    root /var/www/neck-posture/dist;
    index index.html;

    # 开启 gzip（若 Nginx 编译了 brotli 模块，再加 brotli on; 可再省约 15%）
    gzip on;
    gzip_types text/css application/javascript application/json image/svg+xml;
    gzip_min_length 1k;

    # 带 hash 的静态资源长期缓存
    location /assets/ {
        expires 1y;
        add_header Cache-Control "public, immutable";
    }

    # index.html 与 mock 数据不缓存，保证发版后立刻生效
    location = /index.html {
        add_header Cache-Control "no-cache";
    }
    location /mock/ {
        add_header Cache-Control "no-cache";
    }

    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

上传命令示例：

```bash
scp -r dist/* root@<服务器IP>:/var/www/neck-posture/dist/
```

> 本项目没有使用 vue-router，切换视图不改变 URL，因此**不依赖** history fallback。但若部署在子路径（如 `https://xxx.com/neck/`），必须在 `vite.config.js` 里加 `base: '/neck/'` 并重新构建，否则 JS/CSS 会 404。

---

## 五、目录结构及各文件夹职责

```
华为ICT创新赛前端/
├── index.html                  # 入口 HTML：viewport、主题色、首屏防白屏内联样式
├── package.json                # 依赖与脚本（dev / build / preview）
├── vite.config.js              # 构建配置：分包策略、target、dev server
├── .env.example                # 环境变量模板（复制为 .env.local 使用）
│
├── public/                     # 静态资源，构建时原样拷贝到 dist 根目录
│   ├── favicon.svg             # 站点图标（扁平单色，无渐变）
│   └── mock/                   # 本地样例数据（契约 JSON 原样落盘）
│       ├── report-daily.json   # 今日报告：总时长、风险等级、小时明细
│       ├── report-trend.json   # 14 天趋势：每日总时长、基线、趋势判定
│       ├── advice.json         # 当前建议：类型、正文、证据、改善效果
│       ├── device-status.json  # 设备状态：在线、电量、固件版本
│       └── group-overview.json # 群体排行：各设备当日不良占比（契约 v1.4 新增）
│
└── src/
    ├── main.js                 # 应用入口，挂载根组件
    ├── App.vue                 # 布局骨架：顶栏 + 桌面侧栏 + 移动端底部标签栏
    ├── style.css               # 全局样式：设计令牌、重置、布局与响应式断点
    ├── api.js                  # 数据访问层：mock/真实接口切换、超时、解包、错误码、并发容错
    ├── echarts.js              # ECharts 统一注册入口 + init 封装
    ├── utils/
    │   └── format.js           # 展示层格式化：秒→时长、相对时间、日期
    └── components/
        ├── PersonalView.vue    # 个人视图容器：并发取数、两列布局、骨架屏、局部容错
        ├── GroupView.vue       # 群体视图：不良占比排行 + 阈值刻度 + 统计口径
        ├── HourlyBarChart.vue  # 24 小时柱状图（每小时低头总时长）
        ├── TrendLineChart.vue  # 14 天趋势折线 + 基线参考线
        ├── AdviceCard.vue      # 建议卡片：正文 + 证据 + 有用/没用反馈
        └── DeviceStatusCard.vue # 设备状态小卡：在线、电量、固件版本
```

### 各目录职责边界

| 路径 | 职责 | 不该放什么 |
| --- | --- | --- |
| `public/mock/` | 只放**契约原样**的 JSON 样例，字段名一个字都不改 | 前端加工后的数据、临时测试数据 |
| `src/style.css` | 唯一的**设计令牌**来源（颜色、字号、间距、圆角） | 组件私有样式（写在各自的 `<style scoped>`） |
| `src/api.js` | 唯一的网络出口，负责 URL 拼接、超时、`{code,msg,data}` 解包、错误码映射 | 组件里的 `fetch`、业务格式化逻辑 |
| `src/echarts.js` | 唯一的 ECharts 注册处，新增图表类型只改这里 | 具体图表配置（留在各组件内） |
| `src/utils/format.js` | 只做**展示层**转换，不改数据本身 | 请求、状态管理 |
| `src/components/` | 一个文件一个职责，图表组件只接收 props | 跨组件共享状态 |

---

## 六、关键模块与核心功能说明

### 6.1 数据流总览

```
public/mock/*.json  ──┐
                      ├──> api.js（解包 / 超时 / 错误码 / 容错）──> 各视图 ──> 各卡片组件
真实后端 /api/v1/*  ──┘                                            │
                                                                   └──> ECharts 渲染
```

切换数据源**只改环境变量**，`api.js` 之上的所有代码零改动。

### 6.2 `src/api.js` —— 数据访问层

**职责：**

- `USE_MOCK` 由 `VITE_API_BASE` 是否存在自动决定：为空读 `public/mock/*.json`，非空请求真实 REST。
- 统一解包契约响应包 `{ code, msg, data }`，`code !== 0` 直接抛错。
- **业务错误码映射成人话**（契约 v1.4 §3 码表）：`5001` → 「日报生成失败」、`5002` → 「趋势生成失败」、`4004` → 「建议不存在或已删除」等。原来只显示 `code=5001`，用户看不懂，排查还得翻契约。
- **HTTP 非 200 时先读 body 再判断**：契约规定 422（参数校验）与 500（未捕获异常）保留非 200 状态码，但**响应体仍是统一响应包**。原实现直接 `throw new Error('HTTP 422')` 把 `code`/`msg` 丢了，现在优先解析 body 里的业务码。
- `AbortController` 实现 8 秒超时，避免弱网下无限等待。
- `settleAll()` 用 `Promise.allSettled` 并发拉取，**单个失败不影响其他卡片**。

**对外 API：**

| 方法 | 对应接口 | 说明 |
| --- | --- | --- |
| `api.getDaily(deviceId)` | `GET /report/daily` | 今日总时长、风险等级、小时明细 |
| `api.getTrend(deviceId, days)` | `GET /report/trend` | 14 天趋势 + 基线 |
| `api.getAdvice(deviceId)` | `GET /advice` | 当前建议 |
| `api.getDeviceStatus(deviceId)` | `GET /device/{id}/status` | 设备状态 |
| `api.postAdviceFeedback(id, payload)` | `POST /advice/{id}/feedback` | 建议反馈 |
| `api.getGroupOverview(date)` | `GET /group/overview` | 群体排行（契约 v1.4 §3.7 已定义结构） |

> 契约 v1.3 起报告类接口的查询参数一律是 `device_id`（本项目无登录体系），不再有 `userId`。

### 6.3 `src/echarts.js` —— 图表基础设施

**为什么单独抽一个文件：** 原实现在两个图表组件里各写一遍 `echarts.use(...)`，注册项容易漂移——实际就漏了 `MarkLineComponent`，导致趋势图的基线参考线**静默不渲染**（ECharts 缺组件不报错、不警告）。集中注册后只有一处需要维护。

**`initChart(el)`：** 容器尺寸为 0 时返回 `null`（如 `v-show` 隐藏状态），避免画出 0 尺寸画布；开启 `useDirtyRect` 只重绘变化区域，移动端更省电。

> 原来还有一个 `verticalGradient()` 辅助函数给柱状图和折线面积图做渐变填充。两个图表都改成纯色后已无调用方，函数一并删除，不留死代码。

### 6.4 五个核心组件

#### ① `HourlyBarChart.vue` —— 24 小时柱状图

- 数据：`daily.hourly = [{ hour, bad_s }]`，**接口单位是秒，图上显示分钟**，tooltip 显示精确时长。
- **稀疏数组补齐 24 桶**：契约 §3.2 的 `hourly` 示例只列了有低头记录的钟点，而本图定义是「24 小时柱状图」。展示层补齐 0–23 共 24 个桶、缺的钟点记 0（补的是「该小时无记录」这一事实，不涉及新增字段）；同一小时返回多行则累加。这样后端无论返回稀疏还是全量 24 条，图都成立。
- 最差时段：优先用契约字段 `daily.worst_hour`，缺失时从数据中取最大值；**只有这一个小时用琥珀色**，其余柱子一律中性灰。
- 移动端适配：按容器宽度动态计算横轴标签间隔（`pickInterval`），避免 24 个标签糊成一片。
- 用 `ResizeObserver` 监听容器变化，并**过滤 0 尺寸**——切到群体视图时组件被 `v-show` 隐藏，容器变 0×0，若不判断会把画布 resize 成 0，切回来白屏。

#### ② `TrendLineChart.vue` —— 14 天趋势折线 + 基线

- 数据：`trend.series = [{ date, bad_total_s, risk_level }]`、`trend.baseline = { bad_total_s_mean, bad_total_s_std }`。
- 基线参考线用 `markLine` 绘制**琥珀色虚线**，标签显示「基线 1 时 20 分」。全图唯一的彩色就是这条线，折线本身用接近白色的中性色。
- ⚠️ **踩过的坑**：`markLine.yAxis` 必须与 series 的 `data` **同单位**。series 已把秒换算成分钟，若基线仍传秒（如 4788），会远超纵轴范围被裁到画布外，表现为「线不显示」。
- tooltip 额外计算「较基线 ±x%」，让用户直观看到当天偏离程度。

#### ③ `AdviceCard.vue` —— 建议卡片 + 反馈

- 展示：建议类型（姿态提醒 / 活动建议 / 工位调整 / 作息建议）、正文、证据行（最差时段、偏离基线百分比）、改善效果。
- `effect_pct` 为 `null` 时显示「效果评估中 · N 天窗口结束后回填」，不显示 0% 误导用户。
- 反馈交互四态：`idle → submitting → done / error`，失败可重试；提交成功后按钮区替换为「已记录：有用/没用」。
- 请求体：`{ helpful, note }` —— **严格按契约 §3.5，只有这两个字段**；`advice_id` 走 URL 路径，不重复放进 body。
- `note` 为可选补充说明，最长 **255 字符**（契约 §3.5），前端 `maxlength` 与之一致。
- 输入框字号强制 **16px**（移动端媒体查询降到 13px）：iOS Safari 对小于 16px 的输入框聚焦时会自动放大整个页面。

#### ④ `DeviceStatusCard.vue` —— 设备状态小卡

- 展示：在线状态（圆点 + 文案）、电量（数字 + 细进度条，<20% 红 / <50% 黄 / 其余绿）、固件版本、最后上报时间。
- **`battery = 255` 显示「未测量」**（契约 §3.6：255 表示未测量，XIAO ESP32-C3 读不到电量）。不能钳成 100% 显示「满电」——那等于把「测不到」说成「电很足」，进度条也不渲染。
- 跨天处理：`last_seen` 是今天显示「21:40」，不是今天显示「11 月 3 日」，**不截取时分**——否则跨天会让人误以为设备刚上报过。
- 相对时间只在 1 小时内显示，避免静态 mock 跑几天后出现「3 天前」与「在线」自相矛盾。
- 离线状态用**空心圈**而非实心灰点：只靠颜色区分在线/离线，色弱用户分不出来。

#### ⑤ `GroupView.vue` —— 群体视图（契约 v1.4 新增实现）

契约 v1.3 时代 `GET /group/overview` 只登记了接口名、没定义返回结构，本页只能放静态占位图。v1.4 §3.7 定稿后改为真实渲染：

- 数据：`{ date, items: [{ rank, device_id, online, total_s, bad_s, bad_ratio, avg_pitch }] }`，`items` 按 `bad_ratio` 降序，`rank` 从 1 开始。
- 渲染为**排行列表**：序号 + 设备 ID + 在线态 + 不良占比条形 + 一行明细（低头时长 / 监测时长 / 均值俯仰）。
- **条形上叠三条阈值刻度线**（15% / 30% / 50%，来自契约 §3.2 的分级常量），读起来像仪表刻度。
- ⚠️ **刻意没做的事**：契约 §3.7 的响应里**没有 `risk_level`**（那是 `/report/daily` 和 `/report/trend` 的字段）。所以这里不按 `bad_ratio` 自己算风险等级、不贴「预警 / 高风险」标签——那会造出第二套口径。阈值只用作刻度线，`BAD_RATIO_THRESHOLDS` 常量也注明了这一点。
- **空态按契约处理**：`items` 为 `[]` 时显示「当日暂无设备上报」，不做 `null` 判空。
- 页尾附「统计口径」说明卡，把契约 §3.2 的 `bad_total_s` / `total_s` / `bad_ratio` 定义与 class 3 的处理原文摆出来——答辩时可以直接指着讲。

### 6.5 布局与响应式

| 断点 | 导航形式 | 内容布局 |
| --- | --- | --- |
| > 900px | 左侧固定侧边栏（240px） | 个人视图两列（主区 1.6fr 放两张图 / 侧栏 1fr 放建议与设备） |
| 769–900px | 左侧固定侧边栏 | 单列 |
| ≤ 768px | 底部标签栏（`env(safe-area-inset-bottom)` 适配刘海屏） | 单列 |

两个视图用 `ref` 切换，不引入路由。群体视图通过 `defineAsyncComponent` 按需加载，首屏不下载其代码。

> 原布局是「860px 居中单列」——在 1440 屏上两侧各空 300px，四张等宽卡片竖着堆，读起来像文档而不像仪表盘。现在侧栏 240px + 内容区最宽 1440px，桌面端两列非对称分布，图表是明显的视觉主体。

### 6.6 接口字段对照（与契约 v1.4 一致）

| 接口 | `data` 字段 |
| --- | --- |
| `GET /report/daily` | `date`、`bad_total_s`、`session_cnt`、`worst_hour`、`risk_level`、`hourly[{hour, bad_s}]` |
| `GET /report/trend` | `days`、`series[{date, bad_total_s, risk_level}]`、`baseline{bad_total_s_mean, bad_total_s_std}`、`trend` |
| `GET /advice` | `advice_id`、`issued_at`、`advice_type`、`content`、`evidence`、`eval_window_days`、`effect_pct` |
| `GET /device/{id}/status` | `device_id`、`online`、`battery`、`fw_ver`、`last_seen` |
| `GET /group/overview` | `date`、`items[{rank, device_id, online, total_s, bad_s, bad_ratio, avg_pitch}]` |

`risk_level` 枚举：`0` 良好 / `1` 关注 / `2` 预警 / `3` 高风险。
`trend` 枚举：`improving` 改善中 / `stable` 保持稳定 / `worsening` 需注意。
`bad_ratio` 分级阈值：`0.15` / `0.30` / `0.50`（契约 §3.2 冻结）。

### 6.7 视觉规范与去模板化改造

这一版对界面做了一次系统性重构，目的不是「换配色」，而是去掉**AI 生成页面特有的那种一眼可辨的痕迹**。

**判断依据**：区别不在有没有颜色和特效，而在**丰富度放在哪**。模板化界面把颜色和特效铺在 chrome 上——背景、按钮、边框、标签；有设计的界面让 chrome 保持安静，把丰富度集中到一到两个内容时刻。

**设计方向（五行，写下来再动手）**

| 维度 | 内容 |
| --- | --- |
| 产品 | 给长期伏案的学生的姿态监测看板，看的是「低头多久、什么时候、有没有改善」 |
| 性格 | 克制、仪表感、夜间值守的冷静（**不用** clean / modern / minimal 这类描述所有模板的词） |
| 世界 | 深夜自习室的台灯 + 仪器面板 → 中性色偏冷石墨，不用蓝紫 |
| 内容时刻 | ① 24 小时柱状图里最差的那根柱 ② 今日低头总时长这个数字 |
| 签名细节 | 条形图上的三条阈值刻度线；所有数字统一等宽对齐 |

**逐项改造**

| # | 原来的做法 | 现在 | 原因 |
| --- | --- | --- | --- |
| 1 | `#0b1120` / `#0f172a` / `#1e293b`（Tailwind slate 默认色阶） | 石墨阶梯 `#101317` → `#242830` | slate 那套蓝紫灰是模型默认选择，换任何产品都成立 |
| 2 | `#38bdf8` 天蓝 + `#2563eb` 蓝，多色并用 | 中性阶梯 + **一个**琥珀 `#e0a94a` | 全站只有一处彩色，用来指「最差的那个」 |
| 3 | 概览卡 `linear-gradient(135deg,#1e3a8a,#1e293b)` | 纯色面 + 发丝线 | 表面渐变不承载信息 |
| 4 | 柱状图 24 根蓝色渐变柱 | 中性灰柱，仅最差一根琥珀 | 每根都在喊等于没有重点 |
| 5 | 折线图蓝色渐变面积填充 | 纯色折线 + 琥珀虚线基线 | 装饰性填充 |
| 6 | 品牌标记渐变方块 + 渐变 favicon | 扁平单色 glyph | 渐变 logo 方块是最高频的 AI 特征 |
| 7 | 导航图标 👤 👥、建议卡 💡、按钮 👍👎 | 内联 SVG 线性图标 / 直接删掉 | emoji 在 Win/macOS/安卓 三端字形颜色全不同，同一界面会长得不一样 |
| 8 | 在线点 `box-shadow: 0 0 6px` 绿光 | 实心点，无发光 | 发光点不传达任何额外信息 |
| 9 | 选中态整块饱和蓝填充 | 一层很轻的表面差 + 2px 发丝竖线 | chrome 保持安静 |
| 10 | 彩色 pill 徽章（赛事标识 / MOCK / 趋势） | 安静文字 | 徽章除非必要就去掉，必要就做成文字 |
| 11 | 骨架屏 shimmer 循环动画 | 静态占位块 | 无意义的循环动效 |
| 12 | 字重 700/800 | 400 / 500，仅大数字用 500 | 层级靠字号和颜色，不靠加粗 |
| 13 | 字号 11/12/13/14/15/16/17 全用 | 收敛到 11/12/13/14/15 + 大数字 | 尺寸阶梯收敛 |
| 14 | padding 混用 `10px 13px`、`7px 12px`、`2px 7px` | 统一 4px 网格 | 节奏一致 |
| 15 | 圆角 7/9/8/12/5/6/4/2 混用 | 8（控件）/ 12（卡片）/ 16（面板），内层 = 外层 − padding | 圆角有嵌套关系才不脏 |
| 16 | 数字用正文字体 | 全部 `--font-mono` + `tabular-nums` | 数字纵向对齐，读起来像仪表读数 |

**仍然保留的做法**（改造中确认过没问题的）

- 三档文字角色（primary / secondary / muted）——本来就是对的
- 深色主题的层次靠表面阶梯 + 发丝线而不是阴影
- 移动端底部标签栏、`safe-area` 适配、输入框 16px 防缩放、触控热区 ≥40px
- `prefers-reduced-motion` 适配

> 自检方法：把产品名换成另一个产品，这套界面还成立吗？如果成立，说明方向还不够狠。这一版至少在第 2、3、5 项上换名就不成立了——琥珀色刻度、柱状图的单一强调，都是绑在「姿态时长」这个具体内容上的。

---

## 七、环境变量与配置文件说明

### 7.1 环境变量

复制模板：

```bash
cp .env.example .env.local
```

> Windows 未装 Git Bash 时，在 PowerShell 里用 `Copy-Item .env.example .env.local`。

| 变量 | 默认值 | 作用 |
| --- | --- | --- |
| `VITE_API_BASE` | 空 | 真实后端地址。**为空时读本地 mock，非空时请求真实接口** |

`.env.local` 示例（接真实数据时）：

```bash
VITE_API_BASE=http://192.168.1.100:8080
```

改完需**重启 dev server** 或**重新 build**（Vite 的环境变量在构建时静态注入，热更新不生效）。

> 安全提醒：`VITE_` 前缀的变量会被打进前端产物，**只能放公开配置**，绝不能放密钥、Token。

### 7.2 `vite.config.js` 关键配置

| 配置项 | 值 | 作用 |
| --- | --- | --- |
| `server.host` | `true` | 监听所有网卡，手机可通过局域网 IP 访问 |
| `server.port` | `5173` | 固定端口，方便团队约定 |
| `build.target` | `es2019` | 兼容 iOS 14 / 安卓 8 起的 WebView（es2020 的 `?.`、`??` 支持不齐） |
| `build.cssCodeSplit` | `true` | CSS 按 chunk 拆分，避免首屏加载用不到样式 |
| `build.chunkSizeWarningLimit` | `700` | ECharts 本体接近 500KB，单独成 chunk 后告警属正常 |
| `manualChunks` | `echarts` / `vue` / `vendor` | 三个第三方分包独立，可长期命中缓存，改业务代码不用用户重下 |

**接真接口遇到跨域时**，有两种解法：

1. **推荐**：让后端开 CORS，`.env.local` 直接填 `VITE_API_BASE=http://<EIP>:8080`，前端零改动。
2. **后端不便改时**：在 `server` 里开代理（配置文件内已留注释），同时把 `VITE_API_BASE` 设成**同源地址**，让请求先打到 Vite 再转发：

```js
// vite.config.js
server: {
  host: true,
  port: 5173,
  proxy: {
    '/api': { target: 'http://<EIP>:8080', changeOrigin: true }
  }
}
```

```bash
# .env.local
VITE_API_BASE=http://localhost:5173
```

> 注意：`VITE_API_BASE` 为空会退回 mock 模式，所以用代理时**不能留空**，必须填同源地址。这是当前「一个变量决定 mock / 真实」设计的副作用，接入阶段可接受，后续如需更灵活可拆成 `VITE_USE_MOCK` + `VITE_API_BASE` 两个变量。

---

## 八、常见问题与注意事项

### Q1：手机打不开 `http://localhost:5173`

`localhost` / `127.0.0.1` 指的是**设备自己**，手机上打开等于让手机连自己。必须用电脑的**局域网 IP**：

```bash
# Windows
ipconfig          # 看「IPv4 地址」
# macOS / Linux
ifconfig | grep "inet "
```

并确认三件事：手机与电脑连同一 WiFi、`server.host` 已为 `true`、电脑防火墙已放行该端口。

### Q2：趋势图的基线参考线不显示

按顺序排查两点，缺一不可：

1. `src/echarts.js` 是否注册了 `MarkLineComponent`（缺了 ECharts **不报错**，只是不画）。
2. `markLine.data[0].yAxis` 的单位是否与 series 数据一致。series 用分钟，基线就必须 `toMinutes(mean)`。

### Q3：切换到群体视图再切回来，图表变空白

`v-show` 隐藏时容器尺寸变 0，`ResizeObserver` 触发 `chart.resize()` 会把画布压成 0。已在两个图表组件里过滤 `width > 0 && height > 0`，修改时勿删这个判断。

### Q4：iOS 上点输入框，整页被放大

Safari 对 `font-size < 16px` 的输入框聚焦时会自动缩放。`.note-input` 已设 `16px`，仅在大屏（≥480px）降到 13px。新增输入框请沿用此规则。

### Q5：页面顶部一直显示「示例数据 · 来自本地 mock 文件」

这是**刻意设计**，不是 bug。`VITE_API_BASE` 为空即 mock 模式。接真实数据后设好环境变量重新构建，标识会自动消失。

### Q6：演示时日期显示的不是今天

5 个 mock JSON 的日期统一锚定在 **2026-11-08**。演示前需同步修改 `public/mock/*.json` 里的 `date`、`series[].date`、`issued_at`、`last_seen`、`overview.date` 五处，保持时间一致。**不要删掉 MOCK 标识来「解决」这个问题**，那属于虚写数据。

### Q7：启动或构建报 `crypto$2.getRandomValues is not a function`

这是 **Node 16 跑 Vite 5** 的典型报错，Vite 5 需要 Node ≥ 18。升级 Node 后重装依赖：

```bash
rm -rf node_modules package-lock.json
npm install
```

### Q8：构建时提示 chunk 超过 500KB

已在 `vite.config.js` 里把阈值调到 700KB。ECharts 单独分包约 163KB（gzip），属正常体积，无需处理。

### Q9：手机端图表首屏超过 2 秒

实测数据见[第九节](#九答辩讲解要点)。弱网（1.6Mbps / RTT 150ms / 4 倍 CPU 降速）下约 2.18s，瓶颈是 ECharts 分包下载。优先在**服务端开 brotli**（163KB → 138KB）并给 `/assets/*` 长缓存，不必改前端。

### Q10：契约里没有的字段，前端能不能先写个默认值？

**不能。** 按《接口契约》§6.3，缺字段一律在群里提出、由 A 更新契约并升版本号。

群体视图就是这条规则的实例：契约 v1.3 只登记了 `GET /group/overview` 的接口名，返回结构未定义，当时前端显式返回 `null` 并放静态占位图；v1.4 §3.7 定稿后才按结构实现。**没有一次是靠猜字段蒙过去的。**

同理，`/group/overview` 的响应里没有 `risk_level`，前端就不自己按 `bad_ratio` 算风险等级——阈值只用来画刻度线。

---

## 九、答辩讲解要点

### 9.1 一句话讲清项目

> 挂脖设备采集低头姿态数据，云端算出健康结论，这个看板把「我今天低头多久、这半个月在变好还是变差、现在该做什么」三件事，用两张图和两张卡在手机上 2 秒内讲明白。

### 9.2 五个可讲的亮点

**亮点一：契约驱动的开发方式，字段零偏差**

5 个 mock 文件的字段名、类型、枚举值逐条对齐契约 v1.4，没有一处拼写差异。`api.js` 是唯一网络出口，`{code,msg,data}` 解包、错误码映射统一处理。接真数据只改一个环境变量，业务代码零改动。

更值得讲的是**契约升版本时前端怎么跟**：v1.3 把查询参数从 `user_id` 改成 `device_id`，v1.4 定稿了 `/group/overview` 的结构——两次都是先读契约、再改代码，没有一次反向猜字段。群体视图从「静态占位 + 待确认清单」变成「真实排行」，靠的就是契约里多出来的那 20 行。

**亮点二：用像素级验证代替「看起来没问题」**

基线参考线是否真的画出来了？没有靠截图目测，而是通过 CDP 读取 Canvas 像素统计颜色分布：修复前 0 个目标色像素，修复后 1459 个且集中在单一行、该行宽 399px，确认为横贯图表的虚线。同类验证还用于群体视图柱高方向（18 人对应最高柱）和图表在视图切换后的重绘。

这一版重构后又做了一遍：截图像素统计确认全站只出现设计令牌里的 6 个颜色（背景、表面、发丝线、次级文字、主文字、琥珀），**没有一个多余的色相**——渐变、发光、彩色阴影全部清零。

**亮点三：真实测过的性能，不是估算**

无头 Chrome + CDP 网络/CPU 节流，390×844 移动端视口，四档条件实测首屏图表就绪时间：

| 网络条件 | FCP | 图表就绪 | 结论 |
| --- | --- | --- | --- |
| 本地无限制 | 124ms | **218ms** | ✅ |
| 4G 良好 10Mbps / 40ms / 2× CPU | 424ms | **613ms** | ✅ |
| 4G 一般 4Mbps / 100ms / 4× CPU | 976ms | **1539ms** | ✅ |
| 弱网 1.6Mbps / 150ms / 4× CPU | 1704ms | **2180ms** | ⚠️ 超预算 |

弱网超预算的瓶颈定位到 ECharts 分包 163KB 需下载 1183ms，给出的方案是服务端开 brotli（→138KB）而非盲目改代码。

**亮点四：局部容错，弱网不白屏**

原来用 `Promise.all`，任一接口失败整页白屏。改为 `Promise.allSettled` 后，屏蔽 `advice.json` 与 `device-status.json` 实测：今日总时长、风险等级、两张图仍正常显示，页面提示「2 个模块加载失败，已展示可用部分」并提供重新加载。移动端弱网场景下这是可用性底线。

**亮点五：界面是设计过的，不是生成的**

配色只有一条中性阶梯加一个琥珀色，全站唯一的彩色用来指「最差的那一个小时」；图标全部换成内联 SVG 而不是 emoji（emoji 在三个操作系统上字形都不一样）；数字统一等宽对齐；柱状图从 24 根蓝色渐变改成中性灰 + 单根强调。这些决定都能说出理由，而不是「AI 默认长这样」。

### 9.3 主动取舍（体现工程判断）

| 尝试过的优化 | 结果 | 处理 |
| --- | --- | --- |
| 移除 `graphic` 导入 | 只省 10 字节（本来就被 tree-shake） | 保留纯对象写法，代码更干净 |
| `boot.js` 提前发数据请求 | **完全无效**：该文件被打进主包，主包静态依赖 ECharts，整包要等 ECharts 到位才执行；时间线显示 JSON 仍在 1414ms 才发出 | 已删除，不留无效复杂度 |
| 引入 vue-router | 两个视图不值得 20KB+ | 用 `ref` 切换 |
| 引入 UI 组件库 | 页面规模小，反而增加体积 | 原生 CSS + CSS 变量 |
| 引入图标库 | 只需要 2 个图标，库本身比图标大 | 内联 SVG，两段 path |
| 群体视图按 `bad_ratio` 自己算风险等级 | 会造出与后端 `stats.risk_level_of` 并行的第二套口径 | 只画阈值刻度线，不贴等级标签 |

> 答辩时可以强调：**知道什么不该做，和知道该做什么同样重要。**

### 9.4 演示动线建议（约 90 秒）

1. 手机打开页面，指出顶部「示例数据 · 来自本地 mock 文件」——**先讲诚实，再讲功能**。
2. 个人视图从上往下：今日总时长与风险等级（琥珀竖条）→ 24 小时柱状图（指出琥珀色那根是最差时段）→ 14 天趋势（指出琥珀虚线是个人基线，tooltip 显示偏离百分比）。
3. 点「有用」，展示四态交互与「已记录」回执。
4. 切到群体视图：7 台设备按不良占比降序，条形上三条刻度线是 15%/30%/50% 分级阈值，最差那台用琥珀标出。
5. 往下滑到「统计口径」卡，说明不良时长为什么按 `min(bad_duration_s, 60)` 累加、摘下事件为什么不计时长——**这是被评委追问时最稳的一页**。
6. 切回个人视图，强调图表正常重绘（这是修过的真实 bug）。

### 9.5 可能被问到的问题

**Q：群体视图的数据是真的吗？**
A：现在是 mock，接真数据只改一个环境变量。结构严格按契约 v1.4 §3.7，字段一个不多一个不少。契约没给 `risk_level`，所以我们不自己算等级，只把 15%/30%/50% 的阈值画成刻度线——避免前端和后端各有一套口径。

**Q：2 秒渲染怎么保证？**
A：三条措施——ECharts 按需注册并独立分包、群体视图异步加载不占首屏、骨架屏先出内容。实测四档网络三档达标，弱网档靠服务端 brotli 解决。

**Q：数据准不准？**
A：前端不做任何数据加工。接口返回秒，只在展示层转成分钟/小时，原始值可通过 tooltip 和接口响应逐条对齐。这也符合执行方案第 13 节的溯源要求。

**Q：为什么没有登录？**
A：这一版没有账号体系，`device_id` 是唯一键，契约 v1.3 起报告类接口统一按 `device_id` 查询。群体视图要不要做校医鉴权，是留给后续契约版本的问题。

**Q：如果后端字段变了怎么办？**
A：改 `api.js` 一处即可，组件只消费归一化后的对象。这也是把网络层单独抽出来的原因。

---

## 十、相关文档

| 文档 | 位置 | 用途 |
| --- | --- | --- |
| 接口契约 | 团队共享（**v1.4 冻结版**，2026-11-08 修订） | 字段定义的唯一依据，改动需升版本号 |
| 执行方案 | 团队共享 | 交付节奏、分工、验收标准 |
| 构想与技术思路 | 团队共享 | 产品定位与技术选型背景 |
| 前端核对报告 | `D:\工作文件\华为ICT创新赛_前端核对报告.md` | 历史问题的逐项核对与修复记录 |

> **契约 v1.4 对本前端的影响**：REST 响应字段与 v1.3 完全一致，但有两条实质变化——
> ① **`GET /group/overview` 结构定稿**（§3.7），群体视图从静态占位改为真实排行，新增 `public/mock/group-overview.json`；
> ② **§3 补了完整错误码表**（1001 / 4004 / 5000–5005），`api.js` 据此把业务码映射成中文提示，并修正了「HTTP 非 200 时丢掉响应体」的问题。
>
> 其余变更（时长口径、`session_id` 条件必填、class 3 语义、DDL、Redis 键）都在设备侧与云端，前端无需改代码；其中时长口径写进了群体视图的「统计口径」卡，供答辩解释用。

---

## 十一、待确认事项（接真实数据前）

| # | 事项 | 状态 |
| --- | --- | --- |
| 1 | ~~`GET /group/overview` 返回结构未定义~~ | ✅ v1.4 §3.7 已定稿，已实现 |
| 2 | ~~`risk_level` 0–3 的判定阈值未给出~~ | ✅ v1.4 §3.2 给出 0.15 / 0.30 / 0.50 |
| 3 | ~~`hourly` 是否恒为 24 条~~ | ✅ v1.4 示例即稀疏数组，前端已按稀疏兼容 |
| 4 | ~~`battery` 是否也会返回 255~~ | ✅ v1.4 §3.6 明确要求前端渲染为「未测量」 |
| 5 | `POST /advice/{id}/feedback` 未定义响应体 | ⏳ 前端只判断成功，无法读服务端回执 |
| 6 | `/report/daily` 不传 `date` 时的默认行为 | ⏳ 当前固定不传，由后端取 UTC+8 今天 |
| 7 | `/report/trend` 的 `days` 上限 | ⏳ 当前固定 14 天 |
| 8 | 群体视图是否需要校医鉴权 | ⏳ 当前无鉴权，与个人视图同一入口 |

以上确认后由 A 更新契约并升版本号，前端再同步实现。

---

**维护约定**：改动 `src/api.js` 的接口签名、`public/mock/` 的字段或 `src/style.css` 的设计令牌时，请同步更新本 README 第 6.6 / 6.7 节。
