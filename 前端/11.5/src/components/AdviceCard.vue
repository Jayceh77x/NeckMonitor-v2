<script setup>
import { ref, computed, watch } from 'vue'
import { formatDateCN } from '../utils/format'

/**
 * 建议卡片 —— 文字 + 「有用 / 没用」反馈
 * 数据来源：GET /advice 的 data
 * 反馈接口：POST /advice/{id}/feedback  body { helpful: boolean, note?: string }
 *
 * 图标说明：原来标题前挂 💡、两个按钮挂 👍👎、成功提示挂 ✓。
 * 三个 emoji 都在讲同一件事（「这是个建议」），属于典型的装饰性图标，
 * 删掉之后靠文字层级本身就能说清楚，界面也安静很多。
 */
const props = defineProps({
  advice: { type: Object, required: true },
  // 由父组件注入提交函数，便于在 mock / 真实接口之间切换
  submitFn: { type: Function, default: null }
})

const emit = defineEmits(['feedback'])

// idle | submitting | done | error
const status = ref('idle')
const picked = ref(null) // true 有用 / false 没用
const note = ref('')
const errorMsg = ref('')
let requestGeneration = 0

const typeLabel = {
  posture_reminder: '姿态提醒',
  break_suggestion: '活动建议',
  ergonomic_tip: '工位调整',
  sleep_tip: '作息建议'
}

const adviceTypeText = computed(
  () => typeLabel[props.advice.advice_type] || props.advice.advice_type || '姿态建议'
)

const evidenceText = computed(() => {
  const ev = props.advice.evidence
  if (!ev) return ''
  const parts = []
  if (ev.worst_hour != null) parts.push(`最差时段 ${ev.worst_hour} 点`)
  if (ev.baseline_deviation_pct != null) parts.push(`偏离基线 ${ev.baseline_deviation_pct}%`)
  return parts.join(' · ')
})

watch(() => props.advice.advice_id, () => {
  requestGeneration++
  status.value = 'idle'
  picked.value = null
  note.value = ''
  errorMsg.value = ''
})

async function submit(helpful) {
  if (status.value === 'submitting' || status.value === 'done') return
  const adviceId = props.advice.advice_id
  const generation = ++requestGeneration
  picked.value = helpful
  status.value = 'submitting'
  errorMsg.value = ''

  // 请求体严格按契约 3.5：只有 helpful（必填）和 note（可选）。
  // advice_id 走 URL 路径参数，不能重复塞进 body——契约 6.3 明确「不改接口字段」。
  const payload = {
    helpful,
    note: note.value.trim()
  }

  try {
    if (props.submitFn) await props.submitFn(adviceId, payload)
    if (generation !== requestGeneration || adviceId !== props.advice.advice_id) return
    emit('feedback', payload)
    status.value = 'done'
  } catch (e) {
    if (generation !== requestGeneration || adviceId !== props.advice.advice_id) return
    status.value = 'error'
    errorMsg.value = e?.message || '提交失败，请稍后重试'
  }
}

function retry() {
  status.value = 'idle'
  picked.value = null
}
</script>

<template>
  <div class="advice-card">
    <div class="advice-head">
      <span class="advice-type">{{ adviceTypeText }}</span>
      <span class="advice-date num">{{ formatDateCN(advice.issued_at) }}</span>
    </div>

    <p class="advice-content">{{ advice.content }}</p>

    <p v-if="evidenceText" class="advice-evidence">{{ evidenceText }}</p>

    <!-- 改善效果：effect_pct 为 null 表示评估窗口还没结束 -->
    <p class="advice-effect">
      <template v-if="advice.effect_pct != null">
        改善效果
        <strong class="num" :class="advice.effect_pct >= 0 ? 'improved' : 'worsened'">
          {{ advice.effect_pct >= 0 ? '+' : '−' }}{{ Math.abs(advice.effect_pct) }}%
        </strong>
      </template>
      <template v-else>
        效果评估中 · {{ advice.eval_window_days }} 天窗口结束后回填
      </template>
    </p>

    <!-- 反馈区 -->
    <div class="advice-feedback">
      <template v-if="status === 'done'">
        <span class="feedback-done">已记录：{{ picked ? '有用' : '没用' }}</span>
      </template>

      <template v-else-if="status === 'error'">
        <span class="feedback-error">{{ errorMsg }}</span>
        <button class="btn" @click="retry">重试</button>
      </template>

      <template v-else>
        <span class="feedback-label">这条建议有用吗</span>
        <button class="btn" :disabled="status === 'submitting'" @click="submit(true)">有用</button>
        <button class="btn" :disabled="status === 'submitting'" @click="submit(false)">没用</button>
        <span v-if="status === 'submitting'" class="submitting">提交中</span>
      </template>
    </div>

    <input
      v-if="status === 'idle'"
      v-model="note"
      class="note-input"
      type="text"
      maxlength="255"
      placeholder="补充说明，可不填"
      aria-label="补充说明"
    />
  </div>
</template>

<style scoped>
.advice-card {
  padding-top: 12px;
}
.advice-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 8px;
}
.advice-type {
  font-size: 13px;
  font-weight: 500;
  color: var(--text);
}
.advice-date {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-3);
  white-space: nowrap;
}

.advice-content {
  color: var(--text-2);
  line-height: 1.7;
  font-size: 13px;
  margin: 0 0 10px;
}

/* 证据行：一行安静的小字，不做一排彩色标签 */
.advice-evidence {
  font-size: 11px;
  color: var(--text-3);
  margin: 0 0 12px;
}

.advice-effect {
  font-size: 12px;
  color: var(--text-3);
  margin: 0 0 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
/* 健康场景语义：改善=绿，恶化=红 */
.improved {
  color: var(--ok);
}
.worsened {
  color: var(--risk);
}

.advice-feedback {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-height: 36px;
}
.feedback-label {
  font-size: 12px;
  color: var(--text-3);
}
.feedback-done {
  font-size: 12px;
  color: var(--ok);
}
.feedback-error {
  font-size: 12px;
  color: var(--risk);
}
.submitting {
  font-size: 11px;
  color: var(--text-3);
}

.btn {
  background: transparent;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  color: var(--text-2);
  /* 40px 是移动端可点区域下限 */
  min-height: 40px;
  padding: 8px 14px;
  font-size: 12px;
  cursor: pointer;
  transition: color 0.14s ease, border-color 0.14s ease, background-color 0.14s ease;
  -webkit-tap-highlight-color: transparent;
}
.btn:hover:not(:disabled) {
  background: var(--surface-2);
  color: var(--text);
  border-color: var(--text-3);
}
.btn:active:not(:disabled) {
  background: var(--surface-3);
}
.btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.note-input {
  width: 100%;
  margin-top: 12px;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 8px 10px;
  color: var(--text);
  /* 必须 ≥16px：iOS Safari 对小于 16px 的输入框聚焦时会自动放大整个页面 */
  font-size: 16px;
  box-sizing: border-box;
  transition: border-color 0.14s ease;
}
.note-input::placeholder {
  color: var(--text-3);
}
.note-input:focus {
  outline: none;
  border-color: var(--text-3);
}
@media (min-width: 480px) {
  .note-input {
    font-size: 13px;
  }
}
</style>
