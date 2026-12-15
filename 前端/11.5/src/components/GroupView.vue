<script setup>
import { ref, onMounted, onBeforeUnmount, computed } from 'vue'
import { createApi, BAD_RATIO_THRESHOLDS, LOCAL_AI, LOCAL_AI_SOURCE_LABEL } from '../api'
import { formatDuration, formatDateCN, formatOnlineStatus, isComparableSample } from '../utils/format'

/**
 * 群体视图 —— 当日各设备不良占比排行
 *
 * 契约 v1.4 §3.7 已定义 GET /group/overview 的完整结构：
 *   { date, items: [{ rank, device_id, online, total_s, bad_s, bad_ratio, avg_pitch }] }
 *   · items 按 bad_ratio 降序（同值再按 bad_s 降序），rank 从 1 开始
 *   · 只包含当日有事件的设备
 *   · 无数据时 items 为 []，不是 null
 *
 * v1.3 时代这里只能放静态占位图（契约只登记了接口名，没定结构，按 §6.3 不猜）。
 * v1.4 定稿后改为真实渲染。
 *
 * ⚠️ 刻意没做的事：契约 §3.7 的响应里**没有 risk_level**（那是 /report/daily
 *    和 /report/trend 的字段）。所以这里不按 bad_ratio 自己算风险等级、不贴
 *    「预警 / 高风险」标签——那会造出第二套口径。分级阈值只用作条形图上的刻度线。
 */

const props = defineProps({ isMock: Boolean })
const api = createApi(props.isMock)

const loading = ref(true)
const error = ref('')
const overview = ref(null)
let pollTimer

const sourceItems = computed(() => overview.value?.items ?? [])
const items = computed(() => {
  const comparable = []
  const incomparable = []
  for (const item of sourceItems.value) {
    ;(isComparableSample(item) ? comparable : incomparable).push(item)
  }
  // 保持可比项的接口相对顺序，只重排异常项并重新生成连续的展示名次。
  return [
    ...comparable.map((item, index) => ({ ...item, displayRank: index + 1 })),
    ...incomparable.map(item => ({ ...item, displayRank: null }))
  ]
})
const hasData = computed(() => items.value.length > 0)
const hasIncomparable = computed(() => items.value.some(item => !isComparableSample(item)))

/**
 * 副标题用 computed 拼，不用模板里的 <template v-if>。
 * 模板里跨行的 <template> 会留下缩进空白，渲染出「11 月 8 日 ·  按当日」这种双空格。
 */
const viewSub = computed(() => {
  const parts = []
  if (overview.value?.date) parts.push(formatDateCN(overview.value.date))
  parts.push('按当日不良占比降序')
  if (hasData.value) parts.push(`共 ${items.value.length} 台设备`)
  if (hasIncomparable.value) parts.push('异常分母不参与排名')
  return parts.join(' · ')
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    overview.value = await api.getGroupOverview()
  } catch (e) {
    error.value = e?.message || '加载失败'
    overview.value = null
  } finally {
    loading.value = false
  }
}

function loadWhenVisible() {
  if (globalThis.document?.visibilityState !== 'hidden') load()
}

function handleVisibilityChange() {
  if (globalThis.document?.visibilityState !== 'hidden') loadWhenVisible()
}

onMounted(() => {
  globalThis.document?.addEventListener?.('visibilitychange', handleVisibilityChange)
  loadWhenVisible()
  pollTimer = setInterval(loadWhenVisible, 15000)
})
onBeforeUnmount(() => {
  clearInterval(pollTimer)
  globalThis.document?.removeEventListener?.('visibilitychange', handleVisibilityChange)
})

/** 0.63 → "63.0%"；异常分母不得显示为超 100% 或安全比例。 */
function ratioText(r, sample) {
  if (!isComparableSample(sample)) return '数据不可比'
  if (typeof r !== 'number' || Number.isNaN(r)) return '—'
  return `${(r * 100).toFixed(1)}%`
}

/** 条形填充宽度，钳到 0–100%；不可比样本不生成比例条。 */
function barWidth(r, sample) {
  if (!isComparableSample(sample)) return '0%'
  if (typeof r !== 'number' || Number.isNaN(r)) return '0%'
  return `${Math.min(1, Math.max(0, r)) * 100}%`
}

function rankText(sample) {
  return isComparableSample(sample) ? String(sample.displayRank).padStart(2, '0') : '—'
}

/**
 * avg_pitch 是「度 ×100」的整数（契约 §1.4：−18000–18000），正值为低头。
 * 1998.5 → "+20.0°"
 */
function pitchText(v) {
  if (typeof v !== 'number' || Number.isNaN(v)) return '—'
  const deg = v / 100
  return `${deg >= 0 ? '+' : '−'}${Math.abs(deg).toFixed(1)}°`
}
</script>

<template>
  <div class="group-view">
    <div class="view-head">
      <h2 class="view-title">群体视图</h2>
      <p class="view-sub">{{ viewSub }}</p>
    </div>

    <p v-if="isMock" class="mock-note">样例数据 · 来自本地文件</p>
    <p v-else class="view-sub">{{ LOCAL_AI ? LOCAL_AI_SOURCE_LABEL : '真实云端 · 库内日报' }}</p>

    <div v-if="error" class="state-box">
      <p class="state-text">{{ error }}</p>
      <button class="btn-text" @click="load">重新加载</button>
    </div>

    <section v-else class="card">
      <div class="card-head">
        <h3 class="card-title">不良占比排行</h3>
        <span class="card-note">刻度线 = 15% / 30% / 50%</span>
      </div>

      <!-- 加载态：静态占位块，不做循环 shimmer -->
      <div v-if="loading" class="rows">
        <div v-for="n in 5" :key="n" class="row-skeleton"></div>
      </div>

      <!-- 空态：契约明确 items 为 [] 而非 null -->
      <p v-else-if="!hasData" class="empty-hint">当日暂无设备上报</p>

      <ol v-else class="rows">
        <li v-for="(it, i) in items" :key="it.device_id" class="row">
          <span class="row-rank num">{{ rankText(it) }}</span>

          <div class="row-body">
            <div class="row-head">
              <span
                class="status-dot"
                :class="it.online === true ? 'on' : 'off'"
                :aria-label="formatOnlineStatus(it.online)"
              ></span>
              <span class="row-id">{{ it.device_id }}</span>
              <span class="card-note">{{ formatOnlineStatus(it.online) }}</span>
              <span
                class="row-ratio num"
                :class="{ worst: i === 0 && isComparableSample(it) }"
              >{{ ratioText(it.bad_ratio, it) }}</span>
            </div>

            <div class="bar-track">
              <div
                class="bar-fill"
                :class="{ worst: i === 0 && isComparableSample(it) }"
                :style="{ width: barWidth(it.bad_ratio, it) }"
              ></div>
              <!-- 分级阈值刻度线：来自契约 §3.2 的 0.15 / 0.30 / 0.50 -->
              <span
                v-for="t in BAD_RATIO_THRESHOLDS"
                :key="t"
                class="bar-tick"
                :style="{ left: t * 100 + '%' }"
              ></span>
            </div>

            <p class="row-foot">
              低头 {{ formatDuration(it.bad_s) }} · 监测 {{ formatDuration(it.total_s) }} ·
              俯仰 {{ pitchText(it.avg_pitch) }}
            </p>
            <p v-if="!isComparableSample(it)" class="row-foot">
              异常分母 · 不参与占比排名，原始不良增量保留。
            </p>
          </div>
        </li>
      </ol>
    </section>

    <!-- 口径说明：契约 §3.2 的原文口径，摆出来是为了答辩时能指着讲 -->
    <section class="card">
      <h3 class="card-title">统计口径</h3>
      <dl class="def-list">
        <dt>不良占比</dt>
        <dd>当日不良时长 ÷ 当日监测时长。</dd>
        <dt>不良时长</dt>
        <dd>
          每条事件按 <code>min(bad_duration_s, 60)</code> 累加，只统计轻度与重度低头；
          单条超过 60 秒按 60 秒计，防止重复累加。
        </dd>
        <dt>监测时长</dt>
        <dd>
          当日各佩戴会话时长之和（同一 <code>session_id</code> 取首末时间差，不足 60 秒按 60 秒计）。
        </dd>
        <dt>摘下事件</dt>
        <dd>只作为会话结束标记，既不计入不良时长，也不计入监测时长。</dd>
        <dt>分级阈值</dt>
        <dd>15% / 30% / 50%，对应关注、预警、高风险。</dd>
      </dl>
    </section>
  </div>
</template>

<style scoped>
.group-view {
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

.card-note {
  font-size: 11px;
  color: var(--text-3);
}

/* ---------- 排行 ---------- */
.rows {
  list-style: none;
  margin: 12px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 0;
  border-top: 1px solid var(--line);
}
.row:first-child {
  border-top: none;
}

.row-rank {
  flex-shrink: 0;
  width: 20px;
  font-size: 12px;
  color: var(--text-3);
  line-height: 18px;
}

.row-body {
  flex: 1;
  min-width: 0;
}

.row-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.status-dot {
  flex-shrink: 0;
  width: 6px;
  height: 6px;
  border-radius: 50%;
}
.status-dot.on {
  background: var(--ok);
}
/* 离线用空心圈：实心灰点和「在线」的实心绿点只差颜色，色弱用户分不出 */
.status-dot.off {
  background: transparent;
  box-shadow: inset 0 0 0 1px var(--text-3);
}

.row-id {
  font-size: 13px;
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.row-ratio {
  margin-left: auto;
  font-size: 13px;
  color: var(--text-2);
  flex-shrink: 0;
}
/* 全表只有一个高亮：最差的那台。其余保持中性，避免「每行都在喊」 */
.row-ratio.worst {
  color: var(--signal);
}

/* ---------- 条形 ---------- */
.bar-track {
  position: relative;
  height: 6px;
  border-radius: 3px;
  background: var(--surface-3);
  overflow: hidden;
}

.bar-fill {
  height: 100%;
  border-radius: 3px;
  background: var(--text-3);
}
.bar-fill.worst {
  background: var(--signal);
}

/* 阈值刻度：细发丝线压在条形之上 */
.bar-tick {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 1px;
  background: var(--bg);
  opacity: 0.9;
}

.row-foot {
  font-size: 11px;
  color: var(--text-3);
  margin: 6px 0 0;
}

.row-skeleton {
  height: 52px;
  border-radius: 8px;
  background: var(--surface-2);
}
.row-skeleton + .row-skeleton {
  margin-top: 2px;
}

/* ---------- 口径说明 ---------- */
.def-list {
  margin: 12px 0 0;
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 8px 12px;
  font-size: 12px;
  line-height: 1.6;
}
.def-list dt {
  color: var(--text-3);
}
.def-list dd {
  margin: 0;
  color: var(--text-2);
}
.def-list code {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-2);
  background: var(--surface-2);
  border-radius: 4px;
  padding: 1px 4px;
}

/* ---------- 状态 ---------- */
.state-box {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
  padding: 24px 0;
}
.state-text {
  margin: 0;
  font-size: 13px;
  color: var(--risk);
}
.empty-hint {
  font-size: 13px;
  color: var(--text-3);
  padding: 28px 0;
  margin: 0;
  text-align: center;
}
.btn-text {
  background: none;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  color: var(--text-2);
  font-size: 13px;
  min-height: 36px;
  padding: 6px 14px;
  cursor: pointer;
  transition: color 0.14s ease, border-color 0.14s ease;
}
.btn-text:hover {
  color: var(--text);
  border-color: var(--text-3);
}
</style>
