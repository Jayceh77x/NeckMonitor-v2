/**
 * 展示层格式化工具
 *
 * 设计原则：接口返回的原始单位是「秒」（契约 3.2 bad_s / bad_total_s），
 * 只在展示时转成人能读的单位，绝不改动数据本身——这样 PPT 上的数字
 * 仍能逐条对回接口响应，符合执行方案第 13 节的溯源要求。
 */

/** 秒 → "1 小时 12 分钟" / "12 分钟" / "45 秒" */
export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '—'
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} 秒`
  const h = Math.floor(s / 3600)
  const m = Math.round((s % 3600) / 60)
  if (h > 0) return m > 0 ? `${h} 小时 ${m} 分钟` : `${h} 小时`
  return `${m} 分钟`
}

/** 秒 → 分钟数（用于坐标轴刻度，保留整数） */
export function toMinutes(seconds) {
  return Math.round(seconds / 60)
}

/** 秒 → "30 分"（用于 markLine 标签等紧凑场景） */
export function formatMinutesLabel(seconds) {
  const m = Math.round(seconds / 60)
  if (m < 60) return `${m} 分`
  const h = Math.floor(m / 60)
  const rest = m % 60
  return rest > 0 ? `${h} 时 ${rest} 分` : `${h} 时`
}

/** "2026-11-05T14:31:02+08:00" → "14:31" */
export function formatClock(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${hh}:${mm}`
}

/** 相对时间："刚刚" / "12 分钟前" / "3 小时前" / "2 天前" */
export function formatRelative(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const diff = Date.now() - d.getTime()
  if (diff < 0) return formatClock(iso)
  const min = Math.floor(diff / 60000)
  if (min < 1) return '刚刚'
  if (min < 60) return `${min} 分钟前`
  const hr = Math.floor(min / 60)
  if (hr < 24) return `${hr} 小时前`
  const day = Math.floor(hr / 24)
  if (day < 7) return `${day} 天前`
  return formatDateCN(iso)
}

/** "2026-11-05" → "11 月 5 日" */
export function formatDateCN(dateStr) {
  if (!dateStr) return '—'
  const parts = String(dateStr).slice(0, 10).split('-')
  if (parts.length !== 3) return String(dateStr)
  return `${Number(parts[1])} 月 ${Number(parts[2])} 日`
}

/** "2026-11-05" → "11-05"（图表横轴用） */
export function formatMonthDay(dateStr) {
  if (!dateStr) return ''
  return String(dateStr).slice(5, 10)
}

/** 是否今天（用于设备 last_seen 判断，跨天时不能只显示时分） */
export function isToday(iso) {
  if (!iso) return false
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return false
  const now = new Date()
  return (
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate()
  )
}
