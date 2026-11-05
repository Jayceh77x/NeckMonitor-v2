<script setup>
import { computed } from 'vue'
import { formatRelative, isToday, formatClock, formatDateCN } from '../utils/format'

/**
 * 设备状态小卡 —— 在线状态 / 电量 / 固件版本
 * 数据来源：GET /device/{device_id}/status 的 data
 *   { device_id, online, battery, fw_ver, last_seen }
 */
const props = defineProps({
  device: { type: Object, required: true }
})

/**
 * 契约 1.4：battery 取值 0–100，**255 = 未测量**（XIAO ESP32-C3 无法软件读电量，
 * 需外接 200 kΩ 分压到 A0）。原实现把 255 钳到 100 会显示「100%」，
 * 等于把「测不到」说成「满电」，是会被评委追问的错误。
 */
const UNMEASURED_BATTERY = 255

const isUnmeasured = computed(() => props.device.battery === UNMEASURED_BATTERY)

const battery = computed(() => {
  const b = props.device.battery
  if (typeof b !== 'number' || b === UNMEASURED_BATTERY) return null
  return Math.min(100, Math.max(0, b))
})

// 电量分档：<20 危险，<50 偏低，其余正常
const batteryLevel = computed(() => {
  if (battery.value == null) return 'unknown'
  if (battery.value < 20) return 'low'
  if (battery.value < 50) return 'mid'
  return 'ok'
})

const batteryText = computed(() => {
  if (isUnmeasured.value) return '未测量'
  return battery.value == null ? '—' : `${battery.value}%`
})

// 原实现只截取时分（slice(11,19)），跨天时会让人误以为设备刚上报过
const lastSeenText = computed(() => {
  const iso = props.device.last_seen
  if (!iso) return '—'
  return isToday(iso) ? `今天 ${formatClock(iso)}` : formatDateCN(iso)
})

/**
 * 相对时间只在「1 小时内」显示。
 * 原因：mock 数据是静态时间戳，跑几天后会变成「3 天前」，
 * 而 online 仍是 true，两者摆在一起自相矛盾。超过 1 小时就只留绝对时间，
 * 不制造「刚刚上报过」的错觉。
 */
const relativeHint = computed(() => {
  const iso = props.device.last_seen
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const diff = Date.now() - t
  return diff >= 0 && diff < 3600_000 ? formatRelative(iso) : ''
})
</script>

<template>
  <div class="device-card">
    <div class="device-row">
      <span
        class="dot"
        :class="device.online ? 'online' : 'offline'"
        :aria-label="device.online ? '设备在线' : '设备离线'"
      ></span>
      <span class="device-status">{{ device.online ? '在线' : '离线' }}</span>
      <span class="device-id" :title="device.device_id">{{ device.device_id }}</span>
    </div>

    <div class="device-metrics">
      <div class="metric">
        <span class="metric-label">电量</span>
        <span class="metric-value" :class="batteryLevel">{{ batteryText }}</span>
        <div
          v-if="!isUnmeasured"
          class="battery-bar"
          role="progressbar"
          :aria-valuenow="battery ?? 0"
          aria-valuemin="0"
          aria-valuemax="100"
        >
          <div
            class="battery-fill"
            :class="batteryLevel"
            :style="{ width: (battery ?? 0) + '%' }"
          ></div>
        </div>
      </div>

      <div class="metric">
        <span class="metric-label">固件版本</span>
        <span class="metric-value fw">v{{ device.fw_ver || '—' }}</span>
      </div>

      <div class="metric">
        <span class="metric-label">最后上报</span>
        <span class="metric-value time">{{ lastSeenText }}</span>
        <span v-if="relativeHint" class="metric-hint">{{ relativeHint }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.device-card {
  background: var(--surface-2);
  border: 1px solid #334155;
  border-radius: 12px;
  padding: 16px;
}
.device-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  min-width: 0;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.online {
  background: #34d399;
  box-shadow: 0 0 6px #34d399;
}
.offline {
  background: #64748b;
}
.device-status {
  font-weight: 600;
  color: var(--text);
  font-size: 14px;
  flex-shrink: 0;
}
.device-id {
  font-size: 11px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
/* 原 3 列固定 grid 在 360px 屏上每列仅约 90px，
   "最后上报" 的时间会溢出。改成 auto-fit 自动折行。 */
.device-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(88px, 1fr));
  gap: 14px 12px;
}
.metric {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.metric-label {
  font-size: 11px;
  color: #64748b;
}
.metric-value {
  font-size: 16px;
  font-weight: 700;
  color: var(--text);
  line-height: 1.2;
}
.metric-value.low {
  color: #f87171;
}
.metric-value.mid {
  color: #fbbf24;
}
.metric-value.fw {
  font-size: 13px;
  font-weight: 500;
}
/* 「未测量」是状态词不是数字，别用 16px 粗体，免得看着像个读数 */
.metric-value.unknown {
  font-size: 13px;
  font-weight: 500;
  color: #94a3b8;
}
.metric-value.time {
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
}
.metric-hint {
  font-size: 11px;
  color: #64748b;
}
.battery-bar {
  width: 100%;
  height: 4px;
  background: #0f172a;
  border-radius: 2px;
  overflow: hidden;
  margin-top: 2px;
}
.battery-fill {
  height: 100%;
  border-radius: 2px;
  transition: width 0.3s;
  background: #34d399;
}
/* 原来无论电量多少进度条都是绿色，和变红的百分比自相矛盾 */
.battery-fill.mid {
  background: #fbbf24;
}
.battery-fill.low {
  background: #f87171;
}
</style>
