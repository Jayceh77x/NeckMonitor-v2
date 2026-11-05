<script setup>
import { ref, computed } from 'vue'
import { formatDateCN } from '../utils/format'

/**
 * 建议卡片 —— 文字 + 「有用 / 没用」反馈
 * 数据来源：GET /advice 的 data
 * 反馈接口：POST /advice/{id}/feedback  body { helpful: boolean, note?: string }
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

const typeLabel = {
  posture_reminder: '姿态提醒',
  break_suggestion: '活动建议',
  ergonomic_tip: '工位调整',
  sleep_tip: '作息建议'
}

const adviceTypeText = computed(
  () => typeLabel[props.advice.advice_type] || props.advice.advice_type || '姿态建议'
)

async function submit(helpful) {
  if (status.value === 'submitting' || status.value === 'done') return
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
    if (props.submitFn) await props.submitFn(props.advice.advice_id, payload)
    emit('feedback', payload)
    status.value = 'done'
  } catch (e) {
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
      <span class="advice-icon" aria-hidden="true">💡</span>
      <span class="advice-type">{{ adviceTypeText }}</span>
      <span class="advice-date">{{ formatDateCN(advice.issued_at) }}</span>
    </div>

    <p class="advice-content">{{ advice.content }}</p>

    <!-- 证据：契约 advice.evidence -->
    <div v-if="advice.evidence" class="advice-evidence">
      <span v-if="advice.evidence.worst_hour != null" class="tag">
        最差时段 {{ advice.evidence.worst_hour }} 点
      </span>
      <span v-if="advice.evidence.baseline_deviation_pct != null" class="tag">
        偏离基线 {{ advice.evidence.baseline_deviation_pct }}%
      </span>
    </div>

    <!-- 改善效果：effect_pct 为 null 表示评估窗口还没结束 -->
    <div class="advice-effect">
      <template v-if="advice.effect_pct != null">
        改善效果
        <strong :class="advice.effect_pct >= 0 ? 'improved' : 'worsened'">
          {{ advice.effect_pct >= 0 ? '+' : '' }}{{ advice.effect_pct }}%
        </strong>
      </template>
      <template v-else>
        <span class="muted">效果评估中 · {{ advice.eval_window_days }} 天窗口结束后回填</span>
      </template>
    </div>

    <!-- 反馈区 -->
    <div class="advice-feedback">
      <template v-if="status === 'done'">
        <span class="feedback-done">
          <span aria-hidden="true">✓</span>
          已记录：{{ picked ? '有用' : '没用' }}，谢谢反馈
        </span>
      </template>

      <template v-else-if="status === 'error'">
        <span class="feedback-error">{{ errorMsg }}</span>
        <button class="btn btn-ghost" @click="retry">重试</button>
      </template>

      <template v-else>
        <span class="feedback-label">这条建议有用吗？</span>
        <button
          class="btn btn-good"
          :disabled="status === 'submitting'"
          @click="submit(true)"
        >
          <span aria-hidden="true">👍</span> 有用
        </button>
        <button
          class="btn btn-bad"
          :disabled="status === 'submitting'"
          @click="submit(false)"
        >
          <span aria-hidden="true">👎</span> 没用
        </button>
        <span v-if="status === 'submitting'" class="submitting">提交中…</span>
      </template>
    </div>

    <input
      v-if="status === 'idle'"
      v-model="note"
      class="note-input"
      type="text"
      maxlength="255"
      placeholder="补充说明（可选）"
      aria-label="补充说明"
    />
  </div>
</template>

<style scoped>
.advice-card {
  background: var(--surface-2);
  border: 1px solid #334155;
  border-radius: 12px;
  padding: 16px;
}
.advice-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}
.advice-icon {
  font-size: 18px;
  line-height: 1;
}
.advice-type {
  font-weight: 600;
  color: var(--text);
  font-size: 14px;
}
.advice-date {
  margin-left: auto;
  font-size: 12px;
  color: #64748b;
  white-space: nowrap;
}
.advice-content {
  color: #cbd5e1;
  line-height: 1.7;
  font-size: 14px;
  margin: 0 0 12px;
}
.advice-evidence {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.tag {
  background: #0f172a;
  border: 1px solid #334155;
  color: #94a3b8;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 12px;
}
.advice-effect {
  font-size: 13px;
  color: #cbd5e1;
  margin-bottom: 14px;
}
/* 健康场景语义：改善=绿，恶化=红。原来的 .good 用红色 .bad 用绿色，
   在颈椎健康语境里会让人误读成「红色=出问题」，此处纠正。 */
.improved {
  color: #34d399;
}
.worsened {
  color: #f87171;
}
.muted {
  color: #64748b;
}
.advice-feedback {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-height: 44px;
}
.feedback-label {
  font-size: 13px;
  color: var(--text-muted);
}
.feedback-done {
  font-size: 13px;
  color: #34d399;
}
.feedback-error {
  font-size: 13px;
  color: #f87171;
}
.submitting {
  font-size: 12px;
  color: #64748b;
}
.btn {
  border: none;
  border-radius: 8px;
  /* 44px 高是移动端可点区域下限，原 7px padding 只有约 30px，手指容易点空 */
  min-height: 40px;
  padding: 9px 16px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: opacity 0.15s, transform 0.1s;
  -webkit-tap-highlight-color: transparent;
}
.btn:active:not(:disabled) {
  transform: scale(0.97);
}
.btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.btn-good {
  background: #059669;
  color: #fff;
}
.btn-bad {
  background: #475569;
  color: #fff;
}
.btn-ghost {
  background: transparent;
  border: 1px solid #475569;
  color: #cbd5e1;
}
.note-input {
  width: 100%;
  margin-top: 12px;
  background: #0f172a;
  border: 1px solid #334155;
  border-radius: 8px;
  padding: 10px;
  color: var(--text);
  /* 必须 ≥16px：iOS Safari 对小于 16px 的输入框聚焦时会自动放大整个页面 */
  font-size: 16px;
  box-sizing: border-box;
}
.note-input:focus {
  outline: none;
  border-color: var(--accent);
}
@media (min-width: 480px) {
  .note-input {
    font-size: 14px;
  }
}
</style>
