<script setup>
import { ref, onMounted, computed } from 'vue'
import { api, settleAll, isMock } from '../api'
import HourlyBarChart from './HourlyBarChart.vue'
import TrendLineChart from './TrendLineChart.vue'
import AdviceCard from './AdviceCard.vue'
import DeviceStatusCard from './DeviceStatusCard.vue'
import { formatDuration, formatDateCN } from '../utils/format'

/**
 * 个人视图 —— 今日姿态曲线 / 14 天趋势 / 当前建议 / 设备状态
 *
 * 相比原实现的三处改动：
 * 1. 用 allSettled 替代 Promise.all：单个接口失败只影响对应卡片，不再整页白屏。
 * 2. 首屏先渲染骨架，不等 fetch 完成——移动端弱网下体感明显更好。
 * 3. 补上契约里有但没展示的 session_cnt / worst_hour / date。
 *
 * 布局：桌面两列（主区放两张图，侧栏放建议与设备），手机单列。
 * 原来是一列 860px 居中，在 1440 屏上两侧各空 300px，四张等宽卡片竖着堆，
 * 读起来像文档而不像仪表盘。
 */

const loading = ref(true)
const error = ref('') // 全局错误（仅当四个接口全挂）
const partialErrors = ref({})

const daily = ref(null)
const trend = ref(null)
const advice = ref(null)
const device = ref(null)

/**
 * risk_level 的四档配色（契约 §3.2：0 良好 / 1 关注 / 2 预警 / 3 高风险）
 * 语义色已压低饱和度，避免和唯一的数据强调色（琥珀）抢注意力。
 */
const riskMap = {
  0: { label: '良好', color: 'var(--ok)' },
  1: { label: '关注', color: 'var(--watch)' },
  2: { label: '预警', color: 'var(--warn)' },
  3: { label: '高风险', color: 'var(--risk)' }
}

const trendLabel = {
  improving: { text: '改善中', tone: 'good' },
  stable: { text: '保持稳定', tone: 'flat' },
  worsening: { text: '需注意', tone: 'bad' }
}

const risk = computed(() => riskMap[daily.value?.risk_level] ?? { label: '—', color: 'var(--text-3)' })

/**
 * 副标题和图表说明用 computed 拼，不用模板里的 <template v-if>。
 * 原因：模板里跨行的 <template> 会留下缩进空白，渲染出「11 月 8 日 ·  今日」
 * 这种双空格，肉眼能看出来。
 */
const viewSub = computed(() => {
  const d = daily.value?.date
  return d ? `${formatDateCN(d)} · 今日姿态与近两周趋势` : '今日姿态与近两周趋势'
})

const trendSub = computed(() =>
  trend.value?.baseline?.bad_total_s_mean
    ? '每天低头总时长 · 虚线为个人基线'
    : '每天低头总时长'
)
const trendInfo = computed(() => trendLabel[trend.value?.trend] ?? null)
const hasAnyData = computed(() => !!(daily.value || trend.value || advice.value || device.value))
const failedCount = computed(() => Object.keys(partialErrors.value).length)

async function loadAll() {
  loading.value = true
  error.value = ''
  partialErrors.value = {}

  const { data, errors } = await settleAll({
    daily: api.getDaily(),
    trend: api.getTrend(),
    advice: api.getAdvice(),
    device: api.getDeviceStatus()
  })

  daily.value = data.daily ?? null
  trend.value = data.trend ?? null
  advice.value = data.advice ?? null
  device.value = data.device ?? null
  partialErrors.value = errors

  // 四个全失败才算整页错误
  if (!data.daily && !data.trend && !data.advice && !data.device) {
    error.value = Object.values(errors)[0] || '数据加载失败'
  }
  loading.value = false
}

function submitFeedback(adviceId, payload) {
  return api.postAdviceFeedback(adviceId, payload)
}

onMounted(loadAll)
</script>

<template>
  <div class="personal-view">
    <header class="view-head">
      <h2 class="view-title">个人视图</h2>
      <p class="view-sub">{{ viewSub }}</p>
    </header>

    <p v-if="isMock" class="mock-note">示例数据 · 来自本地 mock 文件</p>

    <!-- 整页错误 -->
    <div v-if="error" class="state-box">
      <p class="state-text">{{ error }}</p>
      <button class="btn-primary" @click="loadAll">重新加载</button>
    </div>

    <div v-else class="pv-grid">
      <!-- 主区：今日总时长 + 两张图 -->
      <div class="pv-col">
        <!-- 概览：一个大数字承载整屏的重点，周围全部安静 -->
        <section class="summary">
          <div class="summary-main">
            <p class="summary-label">今日低头总时长</p>
            <p v-if="loading" class="summary-skeleton"></p>
            <p v-else class="summary-value num">{{ formatDuration(daily?.bad_total_s) }}</p>
            <p v-if="!loading" class="summary-meta">
              <span class="num">{{ daily?.session_cnt ?? '—' }}</span> 次佩戴
              <span class="dot-sep" aria-hidden="true">·</span>
              最差 <span class="num">{{ daily?.worst_hour ?? '—' }}</span> 点
            </p>
          </div>

          <!-- 风险等级用一道竖条 + 文字，不做彩色胶囊 -->
          <div class="summary-risk">
            <span class="risk-mark" :style="{ background: loading ? 'var(--line)' : risk.color }"></span>
            <span class="risk-text">{{ loading ? '—' : risk.label }}</span>
          </div>
        </section>

        <!-- 局部失败提示 -->
        <p v-if="failedCount && hasAnyData" class="partial-warn">
          {{ failedCount }} 个模块加载失败，已展示可用部分。
          <button class="btn-text" @click="loadAll">重新加载</button>
        </p>

        <!-- 24 小时柱状图 -->
        <section class="card">
          <div class="card-head">
            <h3 class="card-title">今日姿态分布</h3>
          </div>
          <p class="card-sub">每小时低头累计时长（分钟）</p>
          <HourlyBarChart
            v-if="daily?.hourly?.length"
            :hourly="daily.hourly"
            :worst-hour="daily.worst_hour"
          />
          <div v-else-if="loading" class="sk sk-chart"></div>
          <p v-else class="empty-hint">暂无今日数据</p>
        </section>

        <!-- 14 天趋势 -->
        <section class="card">
          <div class="card-head">
            <h3 class="card-title">14 天趋势</h3>
            <span v-if="trendInfo" class="trend-note" :class="trendInfo.tone">
              {{ trendInfo.text }}
            </span>
          </div>
          <p class="card-sub">{{ trendSub }}</p>
          <TrendLineChart
            v-if="trend?.series?.length"
            :series="trend.series"
            :baseline="trend.baseline || {}"
          />
          <div v-else-if="loading" class="sk sk-chart"></div>
          <p v-else class="empty-hint">暂无趋势数据</p>
        </section>
      </div>

      <!-- 侧栏：建议 + 设备 -->
      <div class="pv-col">
        <section class="card">
          <div class="card-head">
            <h3 class="card-title">当前建议</h3>
          </div>
          <AdviceCard v-if="advice" :advice="advice" :submit-fn="submitFeedback" />
          <div v-else-if="loading" class="sk sk-advice"></div>
          <p v-else class="empty-hint">暂无建议</p>
        </section>

        <section class="card">
          <div class="card-head">
            <h3 class="card-title">设备状态</h3>
          </div>
          <DeviceStatusCard v-if="device" :device="device" />
          <div v-else-if="loading" class="sk sk-device"></div>
          <p v-else class="empty-hint">暂无设备数据</p>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.personal-view {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------- 视图标题 ---------- */
.view-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.view-title {
  font-size: 15px;
  font-weight: 500;
  color: var(--text);
  margin: 0;
}
.view-sub {
  font-size: 12px;
  color: var(--text-3);
  margin: 0;
}
.mock-note {
  font-size: 11px;
  color: var(--text-3);
  margin: -8px 0 0;
}

/* ---------- 两列网格 ---------- */
.pv-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
@media (min-width: 900px) {
  .pv-grid {
    grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
    align-items: start;
  }
}
.pv-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

/* ---------- 概览 ---------- */
.summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 18px 20px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 12px;
}
.summary-main {
  min-width: 0;
}
.summary-label {
  font-size: 12px;
  color: var(--text-3);
  margin: 0 0 6px;
}
.summary-value {
  font-size: clamp(26px, 6vw, 32px);
  font-weight: 500;
  letter-spacing: -0.01em;
  color: var(--text);
  line-height: 1.15;
  margin: 0;
}
.summary-skeleton {
  width: 150px;
  height: 34px;
  margin: 0;
  border-radius: 6px;
  background: var(--surface-2);
}
.summary-meta {
  font-size: 12px;
  color: var(--text-3);
  margin: 8px 0 0;
}
.dot-sep {
  margin: 0 6px;
  color: var(--line-strong);
}

.summary-risk {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  padding-top: 2px;
}
/* 一道 3px 竖条 + 文字，像仪表上的状态指示 */
.risk-mark {
  width: 3px;
  height: 26px;
  border-radius: 1.5px;
}
.risk-text {
  font-size: 13px;
  color: var(--text-2);
}

/* ---------- 卡片内的趋势标注 ---------- */
.trend-note {
  font-size: 12px;
}
.trend-note.good {
  color: var(--ok);
}
.trend-note.flat {
  color: var(--text-3);
}
.trend-note.bad {
  color: var(--risk);
}

/* ---------- 骨架屏：静态占位，不做循环 shimmer ---------- */
.sk {
  display: block;
  border-radius: 8px;
  background: var(--surface-2);
}
.sk-chart {
  width: 100%;
  height: 220px;
}
.sk-advice {
  width: 100%;
  height: 120px;
}
.sk-device {
  width: 100%;
  height: 96px;
}

/* ---------- 状态与操作 ---------- */
.state-box {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 12px;
  padding: 32px 0;
}
.state-text {
  color: var(--risk);
  font-size: 13px;
  margin: 0;
}

/* 深色主题下主按钮用 off-white + 深色字，比彩色按钮更克制 */
.btn-primary {
  background: var(--text);
  color: var(--bg);
  border: none;
  border-radius: 8px;
  min-height: 36px;
  padding: 6px 16px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: opacity 0.14s ease;
}
.btn-primary:hover {
  opacity: 0.88;
}

.btn-text {
  background: none;
  border: none;
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
  text-decoration: underline;
  text-underline-offset: 2px;
}
.btn-text:hover {
  color: var(--text);
}

.empty-hint {
  font-size: 13px;
  color: var(--text-3);
  text-align: center;
  padding: 24px 0;
  margin: 0;
}

.partial-warn {
  font-size: 12px;
  color: var(--text-3);
  margin: -4px 0 0;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
