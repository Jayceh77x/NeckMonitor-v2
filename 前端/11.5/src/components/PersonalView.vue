<script setup>
import { ref, onMounted, onBeforeUnmount, computed, watch } from 'vue'
import { createApi, settleAll, analyzeCloudDaily, CLOUD_READ_ONLY, LEGACY_CLOUD_ANALYSIS, LOCAL_AI, LOCAL_AI_SOURCE_LABEL, REPORT_DATE, DEVICE_ID } from '../api'
import { formatDateTimeCN, isComparableSample } from '../utils/format'
import HourlyBarChart from './HourlyBarChart.vue'
import TrendLineChart from './TrendLineChart.vue'
import AdviceCard from './AdviceCard.vue'
import DeviceStatusCard from './DeviceStatusCard.vue'
import LocalAiPanel from './LocalAiPanel.vue'

const props = defineProps({
  isMock: Boolean,
  active: { type: Boolean, default: true }
})
const api = createApi(props.isMock)
const usesReadOnlyCloud = !props.isMock && CLOUD_READ_ONLY
const localAnalysis = !props.isMock && LOCAL_AI
const legacyCloudAnalysis = usesReadOnlyCloud && LEGACY_CLOUD_ANALYSIS
const reviewUrl = usesReadOnlyCloud && DEVICE_ID === 'neck-001' && REPORT_DATE === '2026-12-14'
  ? import.meta.env.VITE_REVIEW_URL : ''

const loading = ref(true)
const refreshing = ref(false)
const updatedAt = ref({})
const now = ref(Date.now())
let pollTimer
let disposed = false
const error = ref('') // 全局错误（仅当四个接口全挂）
const partialErrors = ref({})

const daily = ref(null)
const trend = ref(null)
const advice = ref(null)
const device = ref(null)
const anomalyDates = ref([])
const analyzingCloud = ref(false)
const cloudAnalysis = ref('')
const dailyIncomparable = computed(() => !!daily.value && !isComparableSample(daily.value))

async function runCloudAnalysis() {
  if (analyzingCloud.value || !daily.value?.total_s || dailyIncomparable.value
      || partialErrors.value.daily) return
  const { date, total_s, bad_total_s, bad_s } = daily.value
  analyzingCloud.value = true
  cloudAnalysis.value = ''
  try {
    const suggestion = await analyzeCloudDaily(total_s, bad_total_s ?? bad_s)
    cloudAnalysis.value = `${date} · 监测 ${total_s} 秒｜${suggestion}`
  } catch (error) {
    cloudAnalysis.value = error.message || '分析暂不可用，请稍后重试。'
  } finally {
    analyzingCloud.value = false
  }
}

const riskLabels = ['良好', '关注', '预警', '高风险']

const trendLabel = {
  improving: { text: '改善中', tone: 'good' },
  stable: { text: '保持稳定', tone: 'flat' },
  worsening: { text: '需注意', tone: 'bad' }
}

const staleReport = computed(() => {
  if (props.isMock || !device.value) return false
  const receivedAt = Date.parse(device.value.last_seen || '')
  const eventAt = Number.isFinite(device.value.latest_ts) ? device.value.latest_ts * 1000 : NaN
  const reference = Number.isFinite(receivedAt) ? receivedAt : eventAt
  // 新鲜度优先看接收时间；事件时间只用于内容展示及旧响应的兼容回退。
  return Number.isFinite(reference) && now.value - reference > 300000
})
const dataState = computed(() => {
  if (loading.value) return '读取中'
  if (partialErrors.value.daily) return daily.value ? '日报更新失败 · 保留值' : '日报读取失败'
  if (partialErrors.value.device) return '设备状态读取失败'
  if (!daily.value) return '无日报数据'
  if (dailyIncomparable.value) return '数据不可比'
  if (!device.value?.latest_ts) return '尚无上报'
  if (device.value.online === false) return '设备离线 · 历史数据'
  if (staleReport.value) return '上报已过期'
  if (device.value.latest_posture_class === 3) return '当前未佩戴'
  if (!(daily.value.total_s > 0)) return '无有效佩戴'
  return riskLabels[daily.value.risk_level] ?? '有有效佩戴数据'
})
const lastReport = computed(() => device.value?.latest_ts
  ? formatDateTimeCN(device.value.latest_ts * 1000) : '尚无上报')
const moduleNames = { daily: '日报', trend: '趋势', advice: '建议', device: '设备' }
const updateTimes = computed(() => {
  const entries = Object.entries(updatedAt.value)
  if (entries.length && new Set(Object.values(updatedAt.value)).size === 1) {
    return formatDateTimeCN(entries[0][1])
  }
  return entries.map(([key, ts]) => `${moduleNames[key]} ${formatDateTimeCN(ts)}`).join(' · ')
})
const failedModules = computed(() => Object.keys(partialErrors.value)
  .map(key => ({ name: moduleNames[key], retained: !!updatedAt.value[key] })))
const failureSummary = computed(() => failedModules.value.map(({ name, retained }) =>
  `${name}更新失败${retained ? '（保留上次成功数据）' : ''}`
).join(' · '))
const monitored = computed(() => durationParts(daily.value?.total_s))
const headDown = computed(() => durationParts(daily.value?.bad_total_s ?? daily.value?.bad_s))
const ratio = computed(() => !dailyIncomparable.value && daily.value?.total_s > 0
  && Number.isFinite(daily.value.bad_ratio)
  ? Math.round(daily.value.bad_ratio * 1000) / 10 : null)
const hasHourlySeries = computed(() => {
  const hourly = daily.value?.hourly
  if (!Array.isArray(hourly) || !hourly.length) return false
  return daily.value.total_s > 0 || dailyIncomparable.value || hourly.some(row => row?.bad_s > 0)
})
const hasTrendSeries = computed(() => !!trend.value?.series?.length
  || !!trend.value?.points?.some(point => point?.bad_s > 0))

function durationParts(value) {
  if (!Number.isFinite(value)) return { value: '—', unit: '' }
  if (value <= 60) return { value, unit: '秒' }
  if (value < 3600) return { value: Math.round(value / 6) / 10, unit: '分钟' }
  return { value: Math.round(value / 360) / 10, unit: '小时' }
}

const periodSummary = computed(() => trend.value?.periodSummary ?? null)
const periodIncomparable = computed(() => !!trend.value?.points?.some(point => !isComparableSample(point)))
const periodRatio = computed(() => {
  if (periodIncomparable.value) return '数据不可比'
  const summary = periodSummary.value
  return summary?.monitoredDays > 0 && Number.isFinite(summary.badRatio)
    ? `${Math.round(summary.badRatio * 1000) / 10}%` : '—'
})

function formatPeriodDuration(value) {
  const seconds = Math.round(value)
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor(seconds % 3600 / 60)
  const remainder = seconds % 60
  return `${hours ? hours + ' 小时 ' : ''}${minutes ? minutes + ' 分 ' : ''}${remainder || !seconds ? remainder + ' 秒' : ''}`
}

const trendSub = computed(() =>
  trend.value?.baseline?.bad_total_s_mean
    ? '每天低头总时长（秒） · 虚线为个人基线'
    : '每天低头总时长（秒）'
)
const trendInfo = computed(() => !dailyIncomparable.value && !periodIncomparable.value
  && daily.value?.total_s > 0 ? trendLabel[trend.value?.trend] ?? null : null)
const hasAnyData = computed(() => !!(daily.value || trend.value || advice.value || device.value))

async function loadAll() {
  if (refreshing.value || disposed) return
  refreshing.value = true
  loading.value = !hasAnyData.value
  error.value = ''

  const { data, errors } = await settleAll({
    daily: api.getDaily(),
    trend: api.getTrend(),
    ...(!usesReadOnlyCloud && !localAnalysis && { advice: api.getAdvice() }),
    device: api.getDeviceStatus()
  })

  if (disposed) return
  now.value = Date.now()
  for (const [key, target] of Object.entries({ daily, trend, advice, device })) {
    if (key in data) {
      target.value = data[key]
      updatedAt.value[key] = now.value
    }
  }
  partialErrors.value = errors

  // 四个全失败才算整页错误
  if (!hasAnyData.value) {
    error.value = Object.values(errors)[0] || '数据加载失败'
  }
  loading.value = false
  refreshing.value = false
}

function submitFeedback(adviceId, payload) {
  return api.postAdviceFeedback(adviceId, payload)
}

let mounted = false
function canLoadVisible() {
  return props.active !== false && globalThis.document?.visibilityState !== 'hidden'
}

function loadWhenVisible() {
  if (disposed || !canLoadVisible()) return
  now.value = Date.now()
  loadAll()
}

function handleVisibilityChange() {
  if (globalThis.document?.visibilityState !== 'hidden') loadWhenVisible()
}

watch(() => props.active, active => {
  if (mounted && active) loadWhenVisible()
})

onMounted(() => {
  mounted = true
  globalThis.document?.addEventListener?.('visibilitychange', handleVisibilityChange)
  loadWhenVisible()
  pollTimer = setInterval(loadWhenVisible, 15000)
})
onBeforeUnmount(() => {
  mounted = false
  disposed = true
  clearInterval(pollTimer)
  globalThis.document?.removeEventListener?.('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <div class="personal-view">
    <section class="summary" aria-labelledby="summary-title">
      <div class="summary-head">
        <div>
          <h2 id="summary-title">个人姿态报告</h2>
          <p>{{ daily?.date || '—' }} · {{ isMock ? '本地样例数据' : localAnalysis ? LOCAL_AI_SOURCE_LABEL : '云端库内日报' }}</p>
        </div>
        <span class="summary-state">{{ riskLabels.includes(dataState) ? '姿态风险 · ' : '' }}{{ dataState }}</span>
      </div>

      <dl class="summary-metrics">
        <div>
          <dt>监测时长</dt>
          <dd class="num">{{ monitored.value }} <small>{{ monitored.unit }}</small></dd>
        </div>
        <div>
          <dt>低头时长</dt>
          <dd class="num head-down">{{ headDown.value }} <small>{{ headDown.unit }}</small></dd>
        </div>
        <div class="summary-ratio">
          <dt>低头占比</dt>
          <dd class="num">
            {{ dailyIncomparable ? '数据不可比' : ratio ?? '—' }}
            <small v-if="!dailyIncomparable && ratio !== null">%</small>
          </dd>
        </div>
      </dl>

      <div
        v-if="ratio !== null"
        class="ratio-track"
        role="meter"
        aria-label="低头时长占监测时长的比例"
        :aria-valuenow="ratio"
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <span :style="{ width: ratio + '%' }"></span>
      </div>

      <div class="report-sync">
      <dl class="summary-source">
        <div>
          <dt>{{ isMock ? '样例上报' : '最后上报（事件时间 · UTC+8）' }}</dt>
          <dd>{{ lastReport }}</dd>
        </div>
      </dl>
      <p class="read-times">最近成功读取（接收时间 · UTC+8） · {{ updateTimes || '—' }}</p>
      <button class="btn-text summary-refresh" :disabled="refreshing" @click="loadAll">
        {{ refreshing ? '更新中…' : '立即刷新（每 15 秒自动更新）' }}
      </button>
      </div>
    </section>

    <div v-if="error" class="state-box" role="status">
      <p class="state-text">{{ error }}</p>
      <button class="btn-primary" @click="loadAll">重新加载</button>
    </div>

    <p v-else-if="failureSummary && hasAnyData" class="partial-warn" role="status">
      {{ failureSummary }}
    </p>

    <div v-if="!error" class="pv-grid">
      <!-- 24 小时柱状图 -->
      <section class="card personal-card">
        <div class="card-head">
          <h3 class="card-title">{{ isMock ? '样例日姿态分布' : REPORT_DATE ? '报告日姿态分布' : '今日姿态分布' }}</h3>
        </div>
        <p class="card-sub">每小时低头累计时长（秒）
          <template v-if="daily?.session_cnt > 0"> · {{ daily.session_cnt }} 次佩戴</template>
          <template v-if="daily?.bad_total_s > 0 && daily.worst_hour != null"> · {{ daily.worst_hour }} 时低头最多</template>
        </p>
        <HourlyBarChart
          v-if="hasHourlySeries"
          :hourly="daily.hourly"
          :worst-hour="daily.worst_hour"
        />
        <div v-else-if="loading" class="sk sk-chart"></div>
        <p v-else class="empty-hint">{{ dailyIncomparable
          ? '数据不可比 · 原始不良增量已保留'
          : daily && !(daily.total_s > 0) ? '无有效佩戴记录' : '暂无姿态数据' }}</p>
      </section>

      <!-- 14 天趋势 -->
      <section class="card personal-card">
        <div class="card-head">
          <h3 class="card-title">近 14 天趋势</h3>
          <span v-if="trendInfo" class="trend-note" :class="trendInfo.tone">
            {{ trendInfo.text }}
          </span>
        </div>
        <p v-if="periodIncomparable" class="period-note">存在异常分母，本周期数据不可比；原始不良增量仍保留。</p>
        <p v-else-if="trend && !periodSummary" class="period-note">周期数据不完整</p>
        <p v-if="periodSummary" class="period-metrics">
          <span>{{ periodSummary.monitoredDays === 0 ? '本周期无有效监测' : '有效佩戴 ' + periodSummary.monitoredDays + ' 天' }}</span>
          <span> · 监测 {{ formatPeriodDuration(periodSummary.totalSeconds).trim() }}</span>
          <span> · 低头 {{ formatPeriodDuration(periodSummary.badSeconds).trim() }}</span>
          <span> · 低头占比 {{ periodRatio }}</span>
        </p>
        <p class="card-sub">{{ trendSub }}</p>
        <TrendLineChart
          v-if="hasTrendSeries"
          :series="trend.series || []"
          :points="trend.points || []"
          :baseline="trend.baseline || {}"
          :anomaly-dates="anomalyDates"
        />
        <div v-else-if="loading" class="sk sk-chart"></div>
        <p v-else class="empty-hint">暂无趋势数据</p>
      </section>
      <!-- 建议与设备 -->
      <section v-if="!localAnalysis" class="card personal-card">
        <div class="card-head">
          <h3 class="card-title">当前建议</h3>
          <button v-if="legacyCloudAnalysis" class="btn-text" type="button"
            :disabled="analyzingCloud || !daily?.total_s || dailyIncomparable || !!partialErrors.daily"
            title="仅向 DeepSeek 发送日报监测时长、低头时长及占比" @click="runCloudAnalysis">
            {{ analyzingCloud ? '分析中…' : 'DeepSeek 分析与建议' }}
          </button>
        </div>
        <p v-if="cloudAnalysis" role="status">{{ cloudAnalysis }}</p>
        <AdviceCard v-if="advice" :advice="advice" :submit-fn="submitFeedback" />
        <div v-else-if="usesReadOnlyCloud">
          <a v-if="reviewUrl" :href="reviewUrl" target="_blank" rel="noopener noreferrer">查看已验证的 AI 建议</a>
          <p class="card-note">{{ reviewUrl
            ? '12 月 14 日 00:29:56–00:30:35，单次佩戴实测上报增量累计 11 秒。需登录答辩页。'
            : '云端只读预览未加载健康建议。' }}</p>
        </div>
        <div v-else-if="loading" class="sk sk-advice"></div>
        <p v-else class="empty-hint">暂无建议</p>
      </section>
      <LocalAiPanel v-else class="card personal-card" :active="active" :report-date="daily?.date"
        @anomaly-dates="anomalyDates = $event" />

      <section class="card personal-card">
        <div class="card-head">
          <h3 class="card-title">设备状态</h3>
        </div>
        <DeviceStatusCard v-if="device" :device="device" :status-text="isMock ? '模拟设备' : partialErrors.device ? '连接状态未知' : staleReport ? '上报已过期' : ''" />
        <div v-else-if="loading" class="sk sk-device"></div>
        <p v-else class="empty-hint">暂无设备数据 · 设备 ID {{ DEVICE_ID || '未配置' }}</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.personal-view {
  --bg: #f2f4f8;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* ---------- 两列网格 ---------- */
.pv-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}
@media (min-width: 860px) {
  .pv-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

/* 读取来源与监测读数 */
.summary {
  padding: clamp(16px, 2vw, 24px);
  border: 1px solid var(--line);
  border-radius: 14px;
  background: #fff;
  color: #252447;
}
.summary-head,
.summary-source {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
}
.summary-head h2 {
  font-size: clamp(20px, 4vw, 25px);
  font-weight: 600;
  margin: 0;
}
.summary-head p,
.read-times {
  font-size: 12px;
  color: #62617b;
  margin: 4px 0 0;
}
.summary-state {
  align-self: flex-start;
  border: 1px solid #dcdbea;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 12px;
}
.summary-metrics {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr)) auto;
  align-items: end;
  gap: 10px;
  margin: 14px 0 8px;
  max-width: 640px;
}
.summary dt {
  font-size: 12px;
  color: #62617b;
}
.summary dd {
  margin: 0;
}
.summary-metrics dd {
  font-size: clamp(23px, 4vw, 36px);
  line-height: 1.25;
}
.summary-metrics small {
  font-family: var(--font-sans);
  font-size: 12px;
}
.summary-metrics .summary-ratio dd {
  font-size: 20px;
}
.head-down {
  color: #8a5114;
}
.ratio-track {
  max-width: 640px;
  height: 7px;
  background: #e8e8f1;
  border-radius: 4px;
  overflow: hidden;
}
.ratio-track span {
  display: block;
  height: 100%;
  background: #c08030;
  border-radius: inherit;
}
.summary-source {
  justify-content: flex-start;
  margin: 10px 0 0;
}
.summary-source div {
  display: flex;
  flex-wrap: wrap;
  gap: 0 8px;
  align-items: baseline;
}
.summary-source dd {
  font-size: 12px;
}
.summary .summary-refresh {
  color: #51516c;
  margin-top: 4px;
  min-height: 30px;
}

.personal-card {
  --surface: #fff;
  --surface-2: #f3f3f8;
  --surface-3: #e7e7f1;
  --line: #dedeea;
  --text: #252447;
  --text-2: #51516c;
  --text-3: #62617b;
  --ok: #236951;
  --watch: #845419;
  --risk: #a23942;
  color: var(--text);
}

@media (min-width: 860px) {
  .summary {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(240px, 1fr);
    column-gap: clamp(32px, 6vw, 90px);
    border-color: #d9dfe9;
  }
  .summary-head { grid-column: 1 / -1; }
  .summary-metrics, .ratio-track { grid-column: 1; max-width: none; }
  .summary-metrics dd { font-size: 48px; }
  .summary-metrics .summary-ratio dd { font-size: 34px; }
  .report-sync {
    grid-column: 2; grid-row: 2 / 4; align-self: center;
    border-left: 1px solid #d9dfe9; padding-left: 24px;
  }
  .report-sync .summary-source { margin-top: 0; }
  .summary-source dd, .summary-source dt, .read-times { font-size: 13px; }
  .personal-card .card-title { font-size: 17px; font-weight: 650; }
}

.period-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 6px;
  margin: 10px 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--text);
  font-size: 13px;
}
.period-metrics span { white-space: nowrap; }
.period-note { margin: 10px 0; color: var(--text-2); }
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
