<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createLocalAiApi, DEPLOYED_DASHBOARD, DEVICE_ID, LOCAL_AI_SOURCE_LABEL } from '../api'

const props = defineProps({
  reportDate: String,
  active: { type: Boolean, default: true }
})
const emit = defineEmits(['anomaly-dates'])
const api = createLocalAiApi()
const showVerifiedWindow = computed(() => DEPLOYED_DASHBOARD && DEVICE_ID === 'neck-001')
const verifiedWindow = {
  start: '2026-12-14T00:29:56',
  end: '2026-12-14T00:30:35',
  href: '/review/session?device=neck-001&start=2026-12-14T00%3A29%3A56&end=2026-12-14T00%3A30%3A35'
}
const kinds = { session: '会话总结', anomaly: '异常复核', daily: '日报解读' }
const statuses = {
  deepseek: 'DeepSeek 结果', simulated: '模拟模型结果', fallback: '本地规则',
  insufficient_data: '有效数据不足', pending: '等待处理', limited: '暂时受限'
}
const classifications = {
  reported_bad_posture: '有低头增量上报', no_bad_increment: '低头增量为零',
  insufficient_data: '有效数据不足'
}
const modelFailures = {
  interrupted: '模型处理已中断', not_configured: '模型尚未配置', request_failed: '模型请求失败',
  unverified_firmware: '固件来源未通过模型门禁', rejected: '模型输出未通过校验',
  quota: '本机分析频次已达上限'
}
const kind = ref('session')
const start = ref('')
const end = ref('')
const intervention = ref('')
const appliedDate = ref('')
const reports = ref([])
const modelMode = ref('')
const selectedId = ref(null)
const selected = computed(() => reports.value.find(report => report.id === selectedId.value) ?? reports.value[0])
const baseline = ref(null)
const comparison = ref(null)
const analyzing = ref(false)
const reading = ref(false)
const comparing = ref(false)
const analysisError = ref('')
const reportError = ref('')
const baselineError = ref('')
let timer
let disposed = false

const timeFormat = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium'
})
const timeText = timestamp => Number.isFinite(timestamp) ? timeFormat.format(timestamp * 1000) : '—'
const percent = ratio => Number.isFinite(ratio) ? `${(ratio * 100).toFixed(1)}%` : '—'
const timestamp = input => Date.parse(`${input}+08:00`) / 1000

function setReports(nextReports) {
  reports.value = nextReports
  emit('anomaly-dates', [...new Set(nextReports
    .filter(report => report.kind === 'anomaly' && Number.isFinite(report.review?.anomaly_ts))
    .map(report => timeText(report.review.anomaly_ts).slice(0, 10)))])
}

async function readReports() {
  if (reading.value || analyzing.value) return
  reading.value = true
  try {
    const result = await api.reports()
    if (disposed) return
    setReports(result.reports)
    modelMode.value = result.model_mode
    reportError.value = ''
  } catch {
    reportError.value = reports.value.length ? '分析列表读取失败，保留上次结果。' : '分析列表暂不可用，请检查本机分析服务。'
  } finally {
    reading.value = false
  }
}

async function analyze() {
  if (analyzing.value || reading.value) return
  const start_ts = timestamp(start.value)
  const end_ts = timestamp(end.value)
  if (!Number.isInteger(start_ts) || !Number.isInteger(end_ts) || end_ts <= start_ts) {
    analysisError.value = '请选择有效时间，结束时间须晚于开始时间。'
    return
  }
  analyzing.value = true
  analysisError.value = ''
  try {
    const report = await api.analyze({ kind: kind.value, start_ts, end_ts })
    if (disposed) return
    const nextReports = reports.value.filter(item => item.id !== report.id)
    setReports([report, ...nextReports])
    selectedId.value = report.id
  } catch (error) {
    analysisError.value = `分析请求失败（${error.message}）。`
  } finally {
    analyzing.value = false
  }
}

async function readBaseline() {
  if (comparing.value) return
  const date = intervention.value
  comparing.value = true
  baselineError.value = ''
  try {
    const result = await api.baseline(date)
    if (disposed) return
    baseline.value = result.baseline
    comparison.value = result.trend
    appliedDate.value = date
  } catch {
    baselineError.value = '个人适配数据读取失败，请重试。'
  } finally {
    comparing.value = false
  }
}

function fillReportDay() {
  if (!props.reportDate) return
  start.value = props.reportDate + 'T00:00:00'
  end.value = timeText(Math.floor(Math.min(Date.now(), timestamp(start.value) * 1000 + 86400000) / 1000)).replace(' ', 'T')
}

function fillSelected() {
  if (!selected.value) return
  kind.value = selected.value.kind
  start.value = timeText(selected.value.start_ts).replace(' ', 'T')
  end.value = timeText(selected.value.end_ts).replace(' ', 'T')
}

function fillVerifiedWindow() {
  kind.value = 'session'
  start.value = verifiedWindow.start
  end.value = verifiedWindow.end
}

let mounted = false
function canReadVisible() {
  return props.active !== false && globalThis.document?.visibilityState !== 'hidden'
}

function readAllWhenVisible() {
  if (disposed || !canReadVisible()) return
  readReports()
  readBaseline()
}

function readReportsWhenVisible() {
  if (!disposed && canReadVisible()) readReports()
}

function handleVisibilityChange() {
  if (globalThis.document?.visibilityState !== 'hidden') readAllWhenVisible()
}

watch(() => props.active, active => {
  if (mounted && active) readAllWhenVisible()
})

onMounted(() => {
  mounted = true
  globalThis.document?.addEventListener?.('visibilitychange', handleVisibilityChange)
  readAllWhenVisible()
  timer = setInterval(readReportsWhenVisible, 15000)
})
onBeforeUnmount(() => {
  mounted = false
  disposed = true
  clearInterval(timer)
  globalThis.document?.removeEventListener?.('visibilitychange', handleVisibilityChange)
})
</script>

<template>
  <section class="ai-panel" aria-labelledby="ai-title">
    <div class="card-head">
      <h3 id="ai-title" class="card-title">姿态分析与建议</h3>
      <span class="tag">{{ LOCAL_AI_SOURCE_LABEL }}</span>
    </div>
    <form @submit.prevent="analyze">
      <label>分析方式
        <select v-model="kind">
          <option v-for="(label, value) in kinds" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <div class="fields">
        <label>开始时间（北京时间）
          <input v-model="start" type="datetime-local" step="1" required>
        </label>
        <label>结束时间（不含此刻）
          <input v-model="end" type="datetime-local" step="1" required>
        </label>
      </div>
      <div class="actions">
        <button class="btn-primary" type="submit" :disabled="analyzing || reading">
          {{ analyzing ? '分析中…' : modelMode === 'deepseek'
            ? 'DeepSeek 分析（门禁通过才出站）' : modelMode === 'off' ? '开始规则分析' : '开始分析' }}
        </button>
        <button v-if="reportDate && kind !== 'anomaly'" class="btn-text" type="button" @click="fillReportDay">填入报告日</button>
        <button v-if="selected" class="btn-text" type="button" @click="fillSelected">使用所选报告的时间</button>
      </div>
      <p v-if="modelMode === 'deepseek'" class="gate-note">
        只有固件来源已验证、窗口存在有效数据且模型额度未超限时才会出站请求 DeepSeek；否则仅保留规则结果。
      </p>
      <div v-if="showVerifiedWindow" class="verified-window">
        <p v-if="modelMode === 'off'">当前手动和自动分析使用规则，可查看已有模型报告。</p>
        <p>12 月 14 日 00:29:56–00:30:35 · 0.3.0-wear 真机上报低头增量累计 11 秒</p>
        <div class="actions">
          <button class="btn-text" type="button" @click="fillVerifiedWindow">填入已验收窗口</button>
          <a :href="verifiedWindow.href" target="_blank" rel="noopener noreferrer">查看真机证据</a>
        </div>
      </div>
      <p v-if="kind === 'anomaly'">异常复核窗口最长 30 分钟。</p>
    </form>
    <p v-if="analysisError" role="status">{{ analysisError }}</p>

    <section aria-labelledby="results-title">
      <div class="card-head">
        <h4 id="results-title">分析结果</h4>
        <button class="btn-text" type="button" :disabled="reading || analyzing" @click="readReports">刷新结果</button>
      </div>
      <p v-if="reportError" role="status">{{ reportError }}</p>
      <p v-else-if="reading && !reports.length" role="status">正在读取分析结果…</p>
      <p v-else-if="!reports.length">暂无自动或手动分析结果。</p>
      <template v-if="selected">
        <label>查看报告
          <select :value="selected.id" @change="selectedId = reports[$event.target.selectedIndex].id">
            <option v-for="report in reports" :key="report.id" :value="report.id">
              {{ timeText(report.start_ts) }} · {{ kinds[report.kind] }} · {{ report.source === 'automatic' ? '自动' : '手动' }}
            </option>
          </select>
        </label>
        <div class="result" aria-live="polite">
          <strong>{{ statuses[selected.status] || '状态待确认' }}</strong>
          <p v-if="modelFailures[selected.model_status]">{{ modelFailures[selected.model_status] }}</p>
          <p>{{ timeText(selected.start_ts) }} 至 {{ timeText(selected.end_ts) }}</p>
          <p v-if="selected.summary">
            相邻上报覆盖 {{ selected.summary.wear_s ?? '—' }} 秒 · 低头 {{ selected.summary.bad_s ?? '—' }} 秒
            · {{ selected.summary.event_count ?? '—' }} 条上报 · 俯仰峰值 {{ selected.summary.peak_pitch_deg ?? '—' }}°
          </p>
          <p v-if="classifications[selected.review?.classification]">复核分类 · {{ classifications[selected.review.classification] }}</p>
          <p v-if="Number.isFinite(selected.review?.anomaly_ts)">异常上报 · {{ timeText(selected.review.anomaly_ts) }}</p>
          <p v-if="selected.review?.evidence">{{ selected.review.evidence }}</p>
          <p v-if="selected.advice">{{ selected.advice }}</p>
        </div>
      </template>
    </section>

    <section aria-labelledby="baseline-title">
      <h4 id="baseline-title">个人适配候选</h4>
      <p v-if="baseline">
        有效样本 {{ baseline.days }} 天
        <template v-if="Number.isFinite(baseline.pitch_p80_deg)"> · 俯仰角第 80 百分位 {{ baseline.pitch_p80_deg }}°</template>
        <template v-if="Number.isFinite(baseline.mean_bad_s)"> · 日均低头 {{ baseline.mean_bad_s }} 秒</template>
      </p>
      <p v-if="baseline?.status === 'insufficient_data'">样本不足，暂不形成候选。</p>
      <p v-else-if="baseline">{{ baseline.suggestion || '候选仅供评估，设备阈值由现有规则控制。' }}</p>
      <form @submit.prevent="readBaseline">
        <label>干预日期（北京时间）
          <input v-model="intervention" type="date">
        </label>
        <button class="btn-text" type="submit" :disabled="comparing">{{ comparing ? '读取中…' : '查看干预趋势' }}</button>
      </form>
      <p v-if="baselineError" role="status">{{ baselineError }}</p>
      <div v-if="appliedDate && comparison" class="result">
        <strong>{{ appliedDate }} · 干预前后观察</strong>
        <p v-if="comparison.before">干预前 {{ comparison.before.days }} 天 · 低头占比 {{ percent(comparison.before.bad_ratio) }}</p>
        <p v-if="comparison.after">干预后 {{ comparison.after.days }} 天 · 低头占比 {{ percent(comparison.after.bad_ratio) }}</p>
        <p v-if="Number.isFinite(comparison.delta_bad_ratio)">
          后期相对前期变化 {{ (comparison.delta_bad_ratio * 100).toFixed(1) }} 个百分点
        </p>
        <p v-else>两侧有效记录不足，暂无法比较。</p>
      </div>
    </section>
  </section>
</template>

<style scoped>
.ai-panel { min-width: 0; overflow-wrap: anywhere; scroll-margin-top: 64px; }
.ai-panel h4 { margin: 0; font-size: 15px; }
.ai-panel form, .ai-panel section { display: grid; gap: 8px; }
.ai-panel section { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--line); }
.ai-panel p { margin: 4px 0; }
.tag, .ai-panel label { font-size: 12px; color: var(--text-2); }
.ai-panel label { display: grid; gap: 4px; min-width: 0; }
.ai-panel select, .ai-panel input {
  box-sizing: border-box; width: 100%; min-width: 0; max-width: 100%;
  padding: 8px; border: 1px solid var(--line); border-radius: 6px;
  background: var(--surface); color: var(--text); font: inherit;
}
.fields { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 185px), 1fr)); }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.verified-window { font-size: 13px; }
.ai-panel button { min-height: 36px; cursor: pointer; }
.ai-panel button:disabled { cursor: wait; opacity: .55; }
.btn-primary {
  background: var(--text); color: var(--bg); border: 0; border-radius: 8px;
  padding: 6px 16px; font: inherit; font-size: 13px; font-weight: 500;
}
.btn-text {
  justify-self: start; background: none; color: var(--text-2); border: 0;
  padding: 0; font: inherit; font-size: 12px; text-decoration: underline; text-underline-offset: 2px;
}
.result { background: var(--surface-2); border: 1px solid var(--line); border-radius: 8px; padding: 10px; }
.result ul { margin: 4px 0; padding-left: 1.5em; }
</style>
