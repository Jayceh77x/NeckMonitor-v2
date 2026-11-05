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
 */

const loading = ref(true)
const error = ref('') // 全局错误（仅当四个接口全挂）
const partialErrors = ref({})

const daily = ref(null)
const trend = ref(null)
const advice = ref(null)
const device = ref(null)

const riskMap = {
  0: { label: '良好', color: '#34d399' },
  1: { label: '关注', color: '#fbbf24' },
  2: { label: '预警', color: '#f97316' },
  3: { label: '高风险', color: '#f87171' }
}

const trendLabel = {
  improving: { text: '改善中', tone: 'good' },
  stable: { text: '保持稳定', tone: 'flat' },
  worsening: { text: '需注意', tone: 'bad' }
}

const risk = computed(() => riskMap[daily.value?.risk_level] ?? { label: '—', color: '#64748b' })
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
    <!-- 顶部元信息：数据日期 + mock 标识 -->
    <div class="meta-row">
      <span v-if="daily?.date" class="meta-date">
        {{ formatDateCN(daily.date) }} 数据
      </span>
      <span v-if="isMock" class="meta-badge" title="当前读取 public/mock 下的本地样例，非真实设备数据">
        示例数据 · MOCK
      </span>
    </div>

    <!-- 整页错误 -->
    <div v-if="error" class="state-box">
      <p class="error-text">加载失败：{{ error }}</p>
      <button class="retry-btn" @click="loadAll">重试</button>
    </div>

    <template v-else>
      <!-- 顶部概览 -->
      <section class="overview">
        <div class="overview-main">
          <span class="overview-label">今日低头总时长</span>
          <span v-if="loading" class="sk sk-value"></span>
          <span v-else class="overview-value">{{ formatDuration(daily?.bad_total_s) }}</span>
        </div>

        <div class="overview-side">
          <div
            class="overview-risk"
            :style="{ borderColor: loading ? '#334155' : risk.color }"
          >
            <span
              class="risk-dot"
              :style="{ background: loading ? '#334155' : risk.color }"
            ></span>
            <span class="risk-label">风险 {{ loading ? '—' : risk.label }}</span>
          </div>

          <div v-if="!loading" class="overview-chips">
            <span class="chip">佩戴 {{ daily?.session_cnt ?? '—' }} 次</span>
            <span class="chip">最差 {{ daily?.worst_hour ?? '—' }} 点</span>
          </div>
        </div>
      </section>

      <!-- 局部失败提示 -->
      <p v-if="failedCount && hasAnyData" class="partial-warn">
        有 {{ failedCount }} 个模块加载失败，已展示可用部分。
        <button class="link-btn" @click="loadAll">重新加载</button>
      </p>

      <!-- 24 小时柱状图 -->
      <section class="card">
        <h2 class="card-title">今日姿态分布</h2>
        <p class="card-sub">每小时低头累计时长</p>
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
        <h2 class="card-title">
          14 天趋势
          <span v-if="trendInfo" class="trend-badge" :class="trendInfo.tone">
            {{ trendInfo.text }}
          </span>
        </h2>
        <p class="card-sub">
          每天低头总时长
          <template v-if="trend?.baseline?.bad_total_s_mean">
            · 虚线为个人基线
          </template>
        </p>
        <TrendLineChart
          v-if="trend?.series?.length"
          :series="trend.series"
          :baseline="trend.baseline || {}"
        />
        <div v-else-if="loading" class="sk sk-chart"></div>
        <p v-else class="empty-hint">暂无趋势数据</p>
      </section>

      <!-- 当前建议 -->
      <section class="card">
        <h2 class="card-title">当前建议</h2>
        <AdviceCard
          v-if="advice"
          :advice="advice"
          :submit-fn="submitFeedback"
        />
        <div v-else-if="loading" class="sk sk-advice"></div>
        <p v-else class="empty-hint">暂无建议</p>
      </section>

      <!-- 设备状态 -->
      <section class="card">
        <h2 class="card-title">设备状态</h2>
        <DeviceStatusCard v-if="device" :device="device" />
        <div v-else-if="loading" class="sk sk-device"></div>
        <p v-else class="empty-hint">暂无设备数据</p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.personal-view {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* ---------- 元信息 ---------- */
.meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-height: 20px;
}
.meta-date {
  font-size: 12px;
  color: #64748b;
}
.meta-badge {
  font-size: 11px;
  color: #fbbf24;
  background: rgba(251, 191, 36, 0.1);
  border: 1px solid rgba(251, 191, 36, 0.3);
  border-radius: 5px;
  padding: 2px 7px;
}

/* ---------- 概览 ---------- */
.overview {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  /* 原实现是死磕一行，360px 屏上「今日低头总时长 1小时12分钟」+ 风险卡会互相挤压 */
  flex-wrap: wrap;
  background: linear-gradient(135deg, #1e3a8a 0%, #1e293b 100%);
  border: 1px solid #334155;
  border-radius: 12px;
  padding: 16px;
}
.overview-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.overview-label {
  font-size: 12px;
  color: #94a3b8;
}
.overview-value {
  font-size: clamp(22px, 7vw, 28px);
  font-weight: 800;
  color: #f8fafc;
  line-height: 1.15;
}
.overview-side {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
}
.overview-risk {
  display: flex;
  align-items: center;
  gap: 7px;
  background: rgba(15, 23, 42, 0.75);
  border: 1px solid;
  border-radius: 9px;
  padding: 7px 12px;
  white-space: nowrap;
}
.risk-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.risk-label {
  font-size: 13px;
  font-weight: 600;
  color: #e2e8f0;
}
.overview-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.chip {
  font-size: 11px;
  color: #94a3b8;
  background: rgba(15, 23, 42, 0.6);
  border-radius: 5px;
  padding: 2px 7px;
  white-space: nowrap;
}

/* ---------- 卡片 ---------- */
.card {
  background: var(--surface);
  border: 1px solid #1e293b;
  border-radius: 12px;
  padding: 14px;
}
.card-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text);
  margin: 0 0 2px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.card-sub {
  font-size: 11px;
  color: #64748b;
  margin: 0 0 10px;
}
.trend-badge {
  font-size: 11px;
  font-weight: 500;
  border-radius: 5px;
  padding: 2px 7px;
}
.trend-badge.good {
  color: #34d399;
  background: rgba(52, 211, 153, 0.12);
}
.trend-badge.flat {
  color: #94a3b8;
  background: rgba(148, 163, 184, 0.12);
}
.trend-badge.bad {
  color: #f87171;
  background: rgba(248, 113, 113, 0.12);
}

/* ---------- 骨架屏 ---------- */
.sk {
  display: block;
  border-radius: 8px;
  background: linear-gradient(90deg, #1e293b 25%, #263449 37%, #1e293b 63%);
  background-size: 400% 100%;
  animation: shimmer 1.4s ease infinite;
}
.sk-value {
  width: 140px;
  height: 30px;
}
.sk-chart {
  width: 100%;
  height: 220px;
}
.sk-advice {
  width: 100%;
  height: 110px;
}
.sk-device {
  width: 100%;
  height: 90px;
}
@keyframes shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}
/* 尊重系统「减少动态效果」设置 */
@media (prefers-reduced-motion: reduce) {
  .sk {
    animation: none;
  }
}

/* ---------- 状态提示 ---------- */
.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 48px 0;
  color: var(--text-muted);
}
.error-text {
  color: #f87171;
  font-size: 14px;
  text-align: center;
  margin: 0;
}
.retry-btn {
  background: var(--accent-strong);
  color: #fff;
  border: none;
  border-radius: 8px;
  min-height: 40px;
  padding: 9px 22px;
  font-size: 14px;
  cursor: pointer;
}
.empty-hint {
  font-size: 13px;
  color: #64748b;
  text-align: center;
  padding: 24px 0;
  margin: 0;
}
.partial-warn {
  font-size: 12px;
  color: #fbbf24;
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.link-btn {
  background: none;
  border: none;
  color: var(--accent);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
  text-decoration: underline;
}
</style>
