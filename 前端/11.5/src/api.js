/** Explicit demo mode; API transport alone never proves hardware provenance. */
const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
export const DEPLOYED_DASHBOARD = API_BASE === '/review/dashboard'
export const DEFAULT_MOCK = !DEPLOYED_DASHBOARD && import.meta.env.VITE_DEMO_MODE === 'true'
const MOCK_BASE = '/mock'
const TIMEOUT_MS = 8000

export const DEVICE_ID = (import.meta.env.VITE_DEVICE_ID || '').trim()

const requestedDate = DEPLOYED_DASHBOARD ? new URLSearchParams(globalThis.location?.search).get('date') : null
export const REPORT_DATE = /^\d{4}-\d{2}-\d{2}$/.test(requestedDate ?? '') ? requestedDate : import.meta.env.VITE_REPORT_DATE || ''
export const CLOUD_READ_ONLY = API_BASE === '/cloud' || DEPLOYED_DASHBOARD
export const LEGACY_CLOUD_ANALYSIS = API_BASE === '/cloud' && import.meta.env.DEV
  && import.meta.env.VITE_LEGACY_CLOUD_AI === '1'
export const LOCAL_AI = DEPLOYED_DASHBOARD || (API_BASE === '/local-data' && import.meta.env.VITE_LOCAL_AI === '1')
export const LOCAL_AI_SOURCE_LABEL = DEPLOYED_DASHBOARD ? 'ECS · 真机上报'
  : import.meta.env.VITE_LOCAL_AI_SOURCE === 'sqlite' ? '本机 SQLite 导入数据' : '本机合成联调数据'

/**
 * 业务错误码 → 人话（契约 v1.4 §3 的码表，逐条对应，新增码须先登记到契约）
 *
 * 原来只把 code 原样抛出来（「接口错误 code=5001」），用户看不懂，
 * 排查时还得回头翻契约。这里直接给出契约里的含义。
 */
const ERROR_TEXT = {
  1001: '参数校验失败',
  4004: '建议不存在或已删除',
  5000: '服务器内部错误',
  5001: '日报生成失败',
  5002: '趋势生成失败',
  5003: '事件落库失败，已转入兜底队列',
  5004: '建议生成失败',
  5005: '反馈写入失败'
}

function codeMessage(code, fallback) {
  return ERROR_TEXT[code] || fallback || `未知错误（code=${code}）`
}

/** 契约统一响应包 { code, msg, data } 的解包 */
function unwrap(json) {
  if (json == null || typeof json !== 'object') {
    throw new Error('响应不是合法 JSON 对象')
  }
  // 真实后端一定带 code；mock 文件也带了，保持一致
  if (json.code !== 0) {
    throw new Error(codeMessage(json.code, json.msg))
  }
  return json.data
}

async function request(path, { method = 'GET', body, headers, timeout = TIMEOUT_MS } = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeout)

  try {
    const resp = await fetch(path, {
      method,
      headers: body ? { 'Content-Type': 'application/json', ...headers } : headers,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal
    })

    /**
     * 契约 v1.4 §3：业务错误统一走 HTTP 200 + code≠0，
     * 只有参数校验（422）与未捕获异常（500）保留非 200。
     * 但这两类响应**仍然带统一响应包**，所以不能像原来那样直接抛 HTTP 状态码、
     * 把 body 里的 code/msg 丢掉——那样 422 只会显示「请求失败 HTTP 422」。
     */
    if (!resp.ok) {
      let payload = null
      try {
        payload = await resp.json()
      } catch {
        /* 非 JSON 响应体（网关错误页等），下面按状态码兜底 */
      }
      if (payload && typeof payload === 'object' && payload.code !== undefined) {
        throw new Error(codeMessage(payload.code, payload.msg))
      }
      if (typeof payload?.detail === 'string') throw new Error(payload.detail)
      throw new Error(`请求失败 HTTP ${resp.status}`)
    }

    return unwrap(await resp.json())
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error(`请求超时（${timeout / 1000}s）`)
    }
    throw e
  } finally {
    clearTimeout(timer)
  }
}

/** 真实接口地址拼接 */
function url(path) {
  if (!API_BASE) throw new Error('云端数据源未配置（VITE_API_BASE）')
  return `${API_BASE}/api/v1${path}`
}

/**
 * `bad_ratio` 的风险分级阈值（契约 v1.4 §3.2 冻结：0.15 / 0.30 / 0.50 → 1/2/3 级）
 *
 * ⚠️ 只用于群体视图条形图上的**刻度参考线**，前端不据此推导 risk_level——
 *    risk_level 是后端字段，日报和趋势接口都会直接给，前端算一遍等于造第二套口径。
 */
export const BAD_RATIO_THRESHOLDS = [0.15, 0.3, 0.5]

export function createLocalAiApi(deviceId = DEVICE_ID) {
  const root = `${API_BASE}/api/local/ai/${encodeURIComponent(deviceId)}`
  return {
    reports: () => request(`${root}/reports`),
    baseline: date => request(`${root}/baseline${date ? '?' + new URLSearchParams({ intervention_date: date }) : ''}`),
    analyze: body => request(`${root}/analyze`, {
      method: 'POST', body, timeout: 20000, headers: { 'X-Local-AI': '1' }
    })
  }
}

export async function analyzeCloudDaily(total, down) {
  const response = await fetch('/manual-analysis', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ total, down }),
    signal: AbortSignal.timeout(20000)
  })
  if (!response.headers.get('content-type')?.startsWith('text/plain')) {
    throw new Error('分析暂不可用，请稍后重试。')
  }
  const message = await response.text()
  if (!response.ok) throw new Error(message)
  return message
}

function summarizePeriod({ days, points }) {
  if (!Array.isArray(points) || !points.length || points.length !== days) return null
  let monitoredDays = 0
  let totalSeconds = 0
  let badSeconds = 0
  for (const point of points) {
    const { total_s, bad_s } = point ?? {}
    if (!Number.isInteger(total_s) || total_s < 0 || !Number.isInteger(bad_s) || bad_s < 0) return null
    if (total_s > 0) monitoredDays++
    totalSeconds += total_s
    badSeconds += bad_s
  }
  return { monitoredDays, totalSeconds, badSeconds, badRatio: totalSeconds ? badSeconds / totalSeconds : null }
}

export function createApi(useMock) {
  return {
    /** GET /report/daily?device_id={id}&date={YYYY-MM-DD} */
    async getDaily(deviceId = DEVICE_ID) {
      if (useMock) return request(`${MOCK_BASE}/report-daily.json`)
      if (!deviceId) throw new Error('请配置 VITE_DEVICE_ID')
      const query = new URLSearchParams({ device_id: deviceId })
      if (REPORT_DATE) query.set('date', REPORT_DATE)
      return request(url(`/report/daily?${query}`))
    },

    /** GET /report/trend?device_id={id}&days=14 */
    async getTrend(deviceId = DEVICE_ID, days = 14) {
      if (!useMock && !deviceId) throw new Error('请配置 VITE_DEVICE_ID')
      const trend = await request(useMock ? `${MOCK_BASE}/report-trend.json`
        : url(`/report/trend?device_id=${encodeURIComponent(deviceId)}&days=${days}`))
      return { ...trend, periodSummary: summarizePeriod(trend) }
    },

    /** GET /advice?device_id={id} */
    async getAdvice(deviceId = DEVICE_ID) {
      if (useMock) return request(`${MOCK_BASE}/advice.json`)
      if (!deviceId) throw new Error('请配置 VITE_DEVICE_ID')
      return request(url(`/advice?device_id=${encodeURIComponent(deviceId)}`))
    },

    /** GET /device/{device_id}/status */
    async getDeviceStatus(deviceId = DEVICE_ID) {
      if (useMock) return request(`${MOCK_BASE}/device-status.json`)
      if (!deviceId) throw new Error('请配置 VITE_DEVICE_ID')
      return request(url(`/device/${encodeURIComponent(deviceId)}/status`))
    },

    /**
     * POST /advice/{id}/feedback
     * body: { helpful: boolean, note?: string }   note 最长 255 字符
     * mock 阶段本地假装成功，保证「有用/没用」按钮可点、有反馈。
     */
    async postAdviceFeedback(adviceId, payload) {
      if (useMock) {
        await new Promise((r) => setTimeout(r, 350))
        return { ok: true }
      }
      return request(url(`/advice/${adviceId}/feedback`), {
        method: 'POST',
        body: payload
      })
    },

    /**
     * GET /group/overview?date={YYYY-MM-DD}
     *
     * 契约 v1.4 §3.7 已定义结构：
     *   { date, items: [{ rank, device_id, online, total_s, bad_s, bad_ratio, avg_pitch }] }
     *   - items 按 bad_ratio 降序（同值再按 bad_s 降序），rank 从 1 开始
     *   - 只包含当日有事件的设备
     *   - 无数据时 items 为 []（**不是 null**）
     *
     * v1.3 时代这里返回 null（结构未定义，不猜）。v1.4 定稿后按契约实现。
     * date 缺省由后端按 UTC+8 今天取，前端不传时不拼参数。
     */
    async getGroupOverview(date = REPORT_DATE) {
      if (useMock) return request(`${MOCK_BASE}/group-overview.json`)
      const q = date ? `?date=${encodeURIComponent(date)}` : ''
      return request(url(`/group/overview${q}`))
    }
  }
}

/**
 * 并发拉取多个接口，单个失败不影响其他卡片。
 * 原来用 Promise.all：任何一个接口挂了整页白屏，移动端弱网下太脆。
 */
export async function settleAll(tasks) {
  const entries = Object.entries(tasks)
  const results = await Promise.allSettled(entries.map(([, p]) => p))
  const data = {}
  const errors = {}
  results.forEach((r, i) => {
    const key = entries[i][0]
    if (r.status === 'fulfilled') data[key] = r.value
    else errors[key] = r.reason?.message || '加载失败'
  })
  return { data, errors }
}
