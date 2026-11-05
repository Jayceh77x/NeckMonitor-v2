# 颈护 · 姿态健康看板（前端）

> 华为 ICT 创新赛参赛作品 · 挂脖姿态监测设备的 Web 数据看板
> 技术栈：Vite 5 + Vue 3 + ECharts 5 · 单页应用 · 移动端优先

---

## 一、项目简介与目标

本项目是「颈护」挂脖式姿态监测设备的**云端数据看板前端**。设备采集用户低头姿态数据上传至云端，本看板负责把数据呈现为可读的健康结论，服务于两类角色：

| 视图 | 使用者 | 回答的问题 |
| --- | --- | --- |
| **个人视图** | 佩戴设备的用户本人 | 我今天低头多久？这半个月在变好还是变差？现在该做什么？ |
| **群体视图** | 校医 / 康复师 / 管理者 | 这批人的风险等级怎么分布？谁需要重点关注？ |

### 交付目标与节奏

| 时间 | 目标 | 当前状态 |
| --- | --- | --- |
| 11 月 8 日前 | 可点击的静态页面，用本地 mock 数据跑通全部交互 | ✅ 已完成 |
| 11 月 17 日那周 | 接入真实设备数据，替换 mock 数据源 | ⏳ 待后端接口就绪 |

### 三条设计红线

1. **不猜字段名**——所有字段以《接口契约》为准，契约未定义的接口显式留空，不编造结构。
2. **不虚写数据**——mock 阶段页面顶部固定展示「示例数据 · MOCK」标识，绝不把样例数据伪装成真实统计。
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

产物输出到 `dist/`，实测 **595KB（raw）/ 205KB（gzip）**，主要文件：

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
│   ├── favicon.svg             # 站点图标
│   └── mock/                   # 本地样例数据（契约 JSON 原样落盘）
│       ├── report-daily.json   # 今日报告：总时长、风险等级、24 小时明细
│       ├── report-trend.json   # 14 天趋势：每日总时长、基线、趋势判定
│       ├── advice.json         # 当前建议：类型、正文、证据、改善效果
│       └── device-status.json  # 设备状态：在线、电量、固件版本
│
└── src/
    ├── main.js                 # 应用入口，挂载根组件
    ├── App.vue                 # 布局骨架：顶栏 + 桌面侧栏 + 移动端底部标签栏
    ├── style.css               # 全局样式：CSS 变量、重置、布局与响应式断点
    ├── api.js                  # 数据访问层：mock/真实接口切换、超时、解包、并发容错
    ├── echarts.js              # ECharts 统一注册入口 + init 封装 + 渐变工具
    ├── utils/
    │   └── format.js           # 展示层格式化：秒→时长、相对时间、日期
    └── components/
        ├── PersonalView.vue    # 个人视图容器：并发取数、骨架屏、局部容错
        ├── GroupView.vue       # 群体视图：风险分布静态占位图 + 待确认清单
        ├── HourlyBarChart.vue  # 24 小时柱状图（每小时低头总时长）
        ├── TrendLineChart.vue  # 14 天趋势折线 + 基线参考线
        ├── AdviceCard.vue      # 建议卡片：正文 + 证据 + 有用/没用反馈
        └── DeviceStatusCard.vue # 设备状态小卡：在线、电量、固件版本
```

### 各目录职责边界

| 路径 | 职责 | 不该放什么 |
| --- | --- | --- |
| `public/mock/` | 只放**契约原样**的 JSON 样例，字段名一个字都不改 | 前端加工后的数据、临时测试数据 |
| `src/api.js` | 唯一的网络出口，负责 URL 拼接、超时、`{code,msg,data}` 解包、错误归一 | 组件里的 `fetch`、业务格式化逻辑 |
| `src/echarts.js` | 唯一的 ECharts 注册处，新增图表类型只改这里 | 具体图表配置（留在各组件内） |
| `src/utils/format.js` | 只做**展示层**转换，不改数据本身 | 请求、状态管理 |
| `src/components/` | 一个文件一个职责，图表组件只接收 props | 跨组件共享状态 |

---

## 六、关键模块与核心功能说明

### 6.1 数据流总览

```
public/mock/*.json  ──┐
                      ├──> api.js（解包 / 超时 / 容错）──> PersonalView ──> 各卡片组件
真实后端 /api/v1/*  ──┘                                      │
                                                             └──> ECharts 渲染
```

切换数据源**只改环境变量**，`api.js` 之上的所有代码零改动。

### 6.2 `src/api.js` —— 数据访问层

**职责：**

- `USE_MOCK` 由 `VITE_API_BASE` 是否存在自动决定：为空读 `public/mock/*.json`，非空请求真实 REST。
- 统一解包契约响应包 `{ code, msg, data }`，`code !== 0` 直接抛错并带上 `msg`。
- `AbortController` 实现 8 秒超时，避免弱网下无限等待。
- `settleAll()` 用 `Promise.allSettled` 并发拉取 4 个接口，**单个失败不影响其他卡片**。

**对外 API：**

| 方法 | 对应接口 | 说明 |
| --- | --- | --- |
| `api.getDaily(userId)` | `GET /report/daily` | 今日总时长、风险等级、24 小时明细 |
| `api.getTrend(userId, days)` | `GET /report/trend` | 14 天趋势 + 基线 |
| `api.getAdvice(userId)` | `GET /advice` | 当前建议 |
| `api.getDeviceStatus(deviceId)` | `GET /device/{id}/status` | 设备状态 |
| `api.postAdviceFeedback(id, payload)` | `POST /advice/{id}/feedback` | 建议反馈 |
| `api.getGroupOverview()` | `GET /group/overview` | **契约未定义返回结构，显式返回 `null`** |

### 6.3 `src/echarts.js` —— 图表基础设施

**为什么单独抽一个文件：** 原实现在两个图表组件里各写一遍 `echarts.use(...)`，注册项容易漂移——实际就漏了 `MarkLineComponent`，导致趋势图的基线参考线**静默不渲染**（ECharts 缺组件不报错、不警告）。集中注册后只有一处需要维护。

**两个工具函数：**

- `initChart(el)`：容器尺寸为 0 时返回 `null`（如 `v-show` 隐藏状态），避免画出 0 尺寸画布；开启 `useDirtyRect` 只重绘变化区域，移动端更省电。
- `verticalGradient(from, to)`：用纯对象写渐变，避免 `new echarts.graphic.LinearGradient()` 把 graphic 模块整块带进包。

### 6.4 四个核心组件

#### ① `HourlyBarChart.vue` —— 24 小时柱状图

- 数据：`daily.hourly = [{ hour, bad_s }]`，**接口单位是秒，图上显示分钟**，tooltip 显示精确时长。
- **稀疏数组补齐 24 桶**：契约 3.2 的 `hourly` 示例只列了有低头记录的钟点，而本图定义是「24 小时柱状图」。展示层补齐 0–23 共 24 个桶、缺的钟点记 0（补的是「该小时无记录」这一事实，不涉及新增字段）；同一小时返回多行则累加。这样后端无论返回稀疏还是全量 24 条，图都成立。
- 最差时段：优先用契约字段 `daily.worst_hour` 高亮为橙色，缺失时从数据中取最大值。
- 移动端适配：按容器宽度动态计算横轴标签间隔（`pickInterval`），避免 24 个「0时/1时…」糊成一片。
- 用 `ResizeObserver` 监听容器变化，并**过滤 0 尺寸**——切到群体视图时组件被 `v-show` 隐藏，容器变 0×0，若不判断会把画布 resize 成 0，切回来白屏。

#### ② `TrendLineChart.vue` —— 14 天趋势折线 + 基线

- 数据：`trend.series = [{ date, bad_total_s, risk_level }]`、`trend.baseline = { bad_total_s_mean, bad_total_s_std }`。
- 基线参考线用 `markLine` 绘制橙色虚线，标签显示「基线 1 时 20 分」。
- ⚠️ **踩过的坑**：`markLine.yAxis` 必须与 series 的 `data` **同单位**。series 已把秒换算成分钟，若基线仍传秒（如 4788），会远超纵轴 0–90 的范围被裁到画布外，表现为「线不显示」。
- tooltip 额外计算「较基线 ±x%」，让用户直观看到当天偏离程度。

#### ③ `AdviceCard.vue` —— 建议卡片 + 反馈

- 展示：建议类型（姿态提醒 / 活动建议 / 工位调整 / 作息建议）、正文、证据标签（最差时段、偏离基线百分比）、改善效果。
- `effect_pct` 为 `null` 时显示「效果评估中 · N 天窗口结束后回填」，不显示 0% 误导用户。
- 反馈交互四态：`idle → submitting → done / error`，失败可重试；提交成功后按钮区替换为「已记录：有用/没用」。
- 请求体：`{ helpful, note }` —— **严格按契约 3.5，只有这两个字段**；`advice_id` 走 URL 路径，不重复放进 body。
- `note` 为可选补充说明，最长 **255 字符**（契约 3.5），前端 `maxlength` 与之一致。
- 输入框字号强制 **16px**（移动端媒体查询降到 14px）：iOS Safari 对小于 16px 的输入框聚焦时会自动放大整个页面。

#### ④ `DeviceStatusCard.vue` —— 设备状态小卡

- 展示：在线状态（圆点 + 文案）、电量（数字 + 进度条，<20% 红色 / <50% 黄色 / 其余绿色）、固件版本、最后上报时间。
- **`battery = 255` 显示「未测量」**（契约 1.4：255 表示未测量，XIAO ESP32-C3 读不到电量）。不能钳成 100% 显示「满电」——那等于把「测不到」说成「电很足」，进度条也不渲染。
- 跨天处理：`last_seen` 是今天显示「今天 14:31」，不是今天显示「11 月 3 日」，**不截取时分**——否则跨天会让人误以为设备刚上报过。
- 相对时间只在 1 小时内显示，避免静态 mock 跑几天后出现「3 天前」与「在线」自相矛盾。

### 6.5 布局与响应式

| 断点 | 导航形式 |
| --- | --- |
| > 768px | 左侧固定侧边栏 |
| ≤ 768px | 底部标签栏（`env(safe-area-inset-bottom)` 适配刘海屏） |

两个视图用 `ref` 切换，不引入路由。群体视图通过 `defineAsyncComponent` 按需加载，首屏不下载其代码。

### 6.6 接口字段对照（与契约一致）

| 接口 | `data` 字段 |
| --- | --- |
| `GET /report/daily` | `date`、`bad_total_s`、`session_cnt`、`worst_hour`、`risk_level`、`hourly[{hour, bad_s}]` |
| `GET /report/trend` | `days`、`series[{date, bad_total_s, risk_level}]`、`baseline{bad_total_s_mean, bad_total_s_std}`、`trend` |
| `GET /advice` | `advice_id`、`issued_at`、`advice_type`、`content`、`evidence`、`eval_window_days`、`effect_pct` |
| `GET /device/{id}/status` | `device_id`、`online`、`battery`、`fw_ver`、`last_seen` |

`risk_level` 枚举：`0` 良好 / `1` 关注 / `2` 预警 / `3` 高风险。
`trend` 枚举：`improving` 改善中 / `stable` 保持稳定 / `worsening` 需注意。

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

Safari 对 `font-size < 16px` 的输入框聚焦时会自动缩放。`.note-input` 已设 `16px`，仅在大屏（≥480px）降到 14px。新增输入框请沿用此规则。

### Q5：页面顶部一直显示「示例数据 · MOCK」

这是**刻意设计**，不是 bug。`VITE_API_BASE` 为空即 mock 模式。接真实数据后设好环境变量重新构建，标识会自动消失。

### Q6：11 月 8 日演示时，日期显示「11 月 5 日」

4 个 mock JSON 的日期都锚定在 2026-11-05，演示前需同步修改 `public/mock/*.json` 里的 `date`、`series[].date`、`issued_at`、`last_seen` 四处，保持时间一致。**不要删掉 MOCK 标识来「解决」这个问题**，那属于虚写数据。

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

**不能。** 按《接口契约》6.3 节，缺字段一律在群里提出、由 A 更新契约并升版本号。当前 `GET /group/overview` 返回结构未定义，代码里显式返回 `null` 并在群体视图标注「静态占位 · 非真实数据」，这是刻意保留的诚实缺口，不是未完成项。

---

## 九、答辩讲解要点

### 9.1 一句话讲清项目

> 挂脖设备采集低头姿态数据，云端算出健康结论，这个看板把「我今天低头多久、这半个月在变好还是变差、现在该做什么」三件事，用两张图和两张卡在手机上 2 秒内讲明白。

### 9.2 五个可讲的亮点

**亮点一：契约驱动的开发方式，字段零偏差**

4 个 mock 文件的字段名、类型、枚举值逐条对齐契约 3.2–3.6，没有一处拼写差异。`api.js` 是唯一网络出口，`{code,msg,data}` 解包统一处理。11/17 接真数据只改一个环境变量，业务代码零改动——这是团队协作效率的直接体现。

**亮点二：用像素级验证代替「看起来没问题」**

基线参考线是否真的画出来了？没有靠截图目测，而是通过 CDP 读取 Canvas 像素，统计橙色（`#f59e0b`）像素点：修复前 0 个，修复后 1459 个且集中在单一行、该行宽 399px，确认为横贯图表的虚线。同类验证还用于群体视图柱高方向（18 人对应最高柱）和图表在视图切换后的重绘。

**亮点三：真实测过的性能，不是估算**

无头 Chrome + CDP 网络/CPU 节流，390×844 移动端视口，四档条件实测首屏图表就绪时间：

| 网络条件 | FCP | 图表就绪 | 结论 |
| --- | --- | --- | --- |
| 本地无限制 | 124ms | **218ms** | ✅ |
| 4G 良好 10Mbps / 40ms / 2× CPU | 424ms | **613ms** | ✅ |
| 4G 一般 4Mbps / 100ms / 4× CPU | 976ms | **1539ms** | ✅ |
| 弱网 1.6Mbps / 150ms / 4× CPU | 1704ms | **2180ms** | ⚠️ 超 180ms |

弱网超预算的瓶颈定位到 ECharts 分包 163KB 需下载 1183ms，给出的方案是服务端开 brotli（→138KB）而非盲目改代码。

**亮点四：局部容错，弱网不白屏**

原来用 `Promise.all`，任一接口失败整页白屏。改为 `Promise.allSettled` 后，屏蔽 `advice.json` 与 `device-status.json` 实测：今日总时长、风险等级、两张图仍正常显示，页面顶部提示「有 2 个模块加载失败，已展示可用部分」并提供重新加载。移动端弱网场景下这是可用性底线。

**亮点五：移动端细节是逐条抠出来的**

- 导航从「汉堡 + 抽屉 + 遮罩」改为**底部标签栏**：两个视图一次点击直达，同时消掉 `top: 53px` 硬编码与滚动锁定冲突。
- 移除 `user-scalable=no`：原来禁止评委双指放大，想看数字做不到。
- 输入框 16px 字号，避免 iOS 聚焦自动放大整页。
- 触控热区统一 ≥40px，手指不点空。
- 24 个小时标签按容器宽度动态抽稀，窄屏不糊成一团。
- 骨架屏 + `prefers-reduced-motion` 适配，尊重系统「减少动态效果」设置。

### 9.3 主动取舍（体现工程判断）

| 尝试过的优化 | 结果 | 处理 |
| --- | --- | --- |
| 移除 `graphic` 导入 | 只省 10 字节（本来就被 tree-shake） | 保留纯对象渐变写法，代码更干净 |
| `boot.js` 提前发数据请求 | **完全无效**：该文件被打进主包，主包静态依赖 ECharts，整包要等 ECharts 到位才执行；时间线显示 JSON 仍在 1414ms 才发出 | 已删除，不留无效复杂度 |
| 引入 vue-router | 两个视图不值得 20KB+ | 用 `ref` 切换 |
| 引入 UI 组件库 | 页面规模小，反而增加体积 | 原生 CSS + CSS 变量 |

> 答辩时可以强调：**知道什么不该做，和知道该做什么同样重要。**

### 9.4 演示动线建议（约 90 秒）

1. 手机打开页面，指出顶部「示例数据 · MOCK」——**先讲诚实，再讲功能**。
2. 个人视图从上往下：今日总时长与风险等级 → 24 小时柱状图（指出橙色最差时段）→ 14 天趋势（指出橙色虚线是个人基线，tooltip 显示偏离百分比）。
3. 点「有用」，展示四态交互与「已记录」回执。
4. 切到群体视图，说明这是**契约未定义时的静态占位**，并展示下方「接真实数据前需确认」清单——把缺口变成加分项。
5. 切回个人视图，强调图表正常重绘（这是修过的真实 bug）。

### 9.5 可能被问到的问题

**Q：为什么群体视图是静态的？**
A：契约里 `GET /group/overview` 只登记了接口名，没定义返回结构。按契约 6.3「缺字段在群里要，由 A 改契约」，我们没有猜字段、没有编数据，而是把待确认的 4 个问题直接列在页面上。接口结构确定后，替换占位图只需改一个组件。

**Q：2 秒渲染怎么保证？**
A：三条措施——ECharts 按需注册并独立分包、群体视图异步加载不占首屏、骨架屏先出内容。实测四档网络三档达标，弱网档靠服务端 brotli 解决。

**Q：数据准不准？**
A：前端不做任何数据加工。接口返回秒，只在展示层转成分钟/小时，原始值可通过 tooltip 和接口响应逐条对齐。这也符合执行方案第 13 节的溯源要求。

**Q：如果后端字段变了怎么办？**
A：改 `api.js` 一处即可，组件只消费归一化后的对象。这也是把网络层单独抽出来的原因。

---

## 十、相关文档

| 文档 | 位置 | 用途 |
| --- | --- | --- |
| 接口契约 | 团队共享（当前 **v1.2 冻结版**，2026-11-05 修订） | 字段定义的唯一依据，改动需升版本号 |
| 执行方案 | 团队共享 | 交付节奏、分工、验收标准 |
| 构想与技术思路 | 团队共享 | 产品定位与技术选型背景 |
| 前端核对报告 | `D:\工作文件\华为ICT创新赛_前端核对报告.md` | 本轮问题的逐项核对与修复记录 |

> **契约 v1.2 对本前端的影响**：REST 部分（第 3 节）字段名与 v1.0 完全一致，四个 mock 文件无需改动。v1.2 的实质变更集中在 MQTT 上报层（`event` 改回 `report`、`bad_duration_s` 明确为增量、`battery` 增 255=未测量、`hourly` 按 UTC+8 切小时），其中 `battery=255` 与 `hourly` 切小时两条会影响展示层，已按上文 6.4 处理。

---

## 十一、待确认事项（接真实数据前）

| # | 事项 | 影响 |
| --- | --- | --- |
| 1 | `GET /group/overview` 返回结构未定义 | 群体视图只能静态占位 |
| 2 | `POST /advice/{id}/feedback` 未定义响应体 | 前端只判断 HTTP 成功，无法读服务端回执 |
| 3 | `risk_level` 0–3 的判定阈值未给出 | 前端只做展示，无法解释「为什么是预警」 |
| 4 | `/report/daily` 不传 `date` 时的默认行为 | 当前固定传当天，语义待确认 |
| 5 | `/report/trend` 的 `days` 上限 | 当前固定 14 天 |
| 6 | `hourly` 是否恒为 24 条、还是只返回有记录的钟点 | 前端已按「稀疏也兼容」补齐 24 桶，确认后可简化 |
| 7 | `/device/{id}/status` 的 `battery` 是否也会返回 255（未测量） | 前端已按契约 1.4 显示「未测量」，需后端确认透传原值 |

以上确认后由 A 更新契约并升版本号，前端再同步实现。

---

**维护约定**：改动 `src/api.js` 的接口签名或 `public/mock/` 的字段时，请同步更新本 README 第 6.6 节与第 7 节。
