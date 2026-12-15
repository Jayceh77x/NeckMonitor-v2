/**
 * 展示层格式化工具
 *
 * 设计原则：接口返回的原始单位是「秒」（契约 3.2 bad_s / bad_total_s），
 * 只在展示时转成人能读的单位，绝不改动数据本身——这样 PPT 上的数字
 * 仍能逐条对回接口响应，符合执行方案第 13 节的溯源要求。
 */

const UTC8 = 'Asia/Shanghai'
const clockFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: UTC8, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
})
const dateTimeFormatter = new Intl.DateTimeFormat('sv-SE', {
  timeZone: UTC8, dateStyle: 'short', timeStyle: 'medium'
})
const dateFormatter = new Intl.DateTimeFormat('en-CA', {
  timeZone: UTC8, year: 'numeric', month: '2-digit', day: '2-digit'
})

function validDate(value) {
  const date = value instanceof Date ? value : new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function utc8DateParts(value) {
  const date = validDate(value)
  if (!date) return null
  const parts = Object.fromEntries(dateFormatter.formatToParts(date)
    .filter(part => part.type !== 'literal').map(part => [part.type, part.value]))
  return { year: Number(parts.year), month: Number(parts.month), day: Number(parts.day) }
}

/** 秒 → "1 小时 12 分钟" / "12 分钟" / "45 秒" */
export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '—'
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} 秒`
  const totalMinutes = Math.round(s / 60)
  const h = Math.floor(totalMinutes / 60)
  const m = totalMinutes % 60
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

/** ISO 时间 → UTC+8 的 "14:31" */
export function formatClock(iso) {
  if (!iso) return '—'
  const date = validDate(iso)
  return date ? clockFormatter.format(date) : '—'
}

/** 时间戳（毫秒）、Date 或 ISO → UTC+8 的完整日期时间。 */
export function formatDateTimeCN(value) {
  if (value == null || value === '') return '—'
  const date = validDate(value)
  return date ? dateTimeFormatter.format(date) : '—'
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

/** 契约日期或 ISO 时间 → UTC+8 的 "11 月 5 日" */
export function formatDateCN(dateStr) {
  if (!dateStr) return '—'
  const text = String(dateStr)
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text)
  if (dateOnly) return `${Number(dateOnly[2])} 月 ${Number(dateOnly[3])} 日`
  const parts = utc8DateParts(text)
  if (parts) return `${parts.month} 月 ${parts.day} 日`
  const legacy = text.slice(0, 10).split('-')
  return legacy.length === 3 ? `${Number(legacy[1])} 月 ${Number(legacy[2])} 日` : text
}

/** "2026-11-05" → "11-05"（图表横轴用） */
export function formatMonthDay(dateStr) {
  if (!dateStr) return ''
  return String(dateStr).slice(5, 10)
}

/** 按 UTC+8 日历日判断是否今天，避免宿主时区改变跨天结果。 */
export function isToday(iso) {
  if (!iso) return false
  const date = utc8DateParts(iso)
  const now = utc8DateParts(new Date())
  return !!date && !!now
    && date.year === now.year && date.month === now.month && date.day === now.day
}

/** 在线态三值展示；null/undefined 均不得落入离线。 */
export function formatOnlineStatus(online) {
  if (online == null) return '未知'
  return online ? '在线' : '离线'
}

/** 异常分母不可用于占比、风险或排名；原始不良增量仍应保留展示。 */
export function isComparableSample(sample) {
  if (!sample || typeof sample !== 'object') return false
  const total = sample.total_s
  // undefined 表示旧结构没有 bad_total_s；显式 null 则是非法读数，不能回退放行。
  const bad = sample.bad_total_s === undefined ? sample.bad_s : sample.bad_total_s
  if (!Number.isFinite(total) || !Number.isFinite(bad)) return false
  if (total < 0 || bad < 0) return false
  return bad <= total
}
