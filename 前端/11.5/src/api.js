/**
 * 数据访问层
 *
 * 现在（11/08 静态交付阶段）：读 public/mock/*.json 本地文件，字段严格照抄契约 v1.4。
 * 接真数据时：只改环境变量，业务代码零改动。
 *
 * 接真接口的做法：
 *   1. 在项目根目录建 .env.local，写 VITE_API_BASE=http://<EIP>:8080
 *   2. 重启 dev server / 重新 build
 * 之后本文件所有请求会自动走真实 REST，mock 分支整体失效。
 *
 * ⚠️ 契约红线（接口契约 v1.4 §6.3）：C 不改字段、不猜字段名。
 */

const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
const USE_MOCK = !API_BASE
const MOCK_BASE = '/mock'
const TIMEOUT_MS = 8000

// 演示用的固定设备 ID。契约 v1.3 起报告类接口一律按 device_id 查询——本项目无登录体系，
// device_id 是唯一可用键，因此不再保留 DEMO_USER_ID。
export const DEMO_DEVICE_ID = '65a1b2c3d4e5f6a7b8c9d0e1_esp32c3'

export const isMock = USE_MOCK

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

async function request(path, { method = 'GET', body } = {}) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS)

  try {
    const resp = await fetch(path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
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
      throw new Error(`请求失败 HTTP ${resp.status}`)
    }

    return unwrap(await resp.json())
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error(`请求超时（${TIMEOUT_MS / 1000}s）`)
    }
    throw e
  } finally {
    clearTimeout(timer)
  }
}

/** 真实接口地址拼接 */
function url(path) {
  return `${API_BASE}/api/v1${path}`
}

/**
 * `bad_ratio` 的风险分级阈值（契约 v1.4 §3.2 冻结：0.15 / 0.30 / 0.50 → 1/2/3 级）
 *
 * ⚠️ 只用于群体视图条形图上的**刻度参考线**，前端不据此推导 risk_level——
 *    risk_level 是后端字段，日报和趋势接口都会直接给，前端算一遍等于造第二套口径。
 */
export const BAD_RATIO_THRESHOLDS = [0.15, 0.3, 0.5]

export const api = {
  /** GET /report/daily?device_id={id}&date={YYYY-MM-DD} */
  getDaily(deviceId = DEMO_DEVICE_ID) {
    if (USE_MOCK) return request(`${MOCK_BASE}/report-daily.json`)
    return request(url(`/report/daily?device_id=${deviceId}`))
  },

  /** GET /report/trend?device_id={id}&days=14 */
  getTrend(deviceId = DEMO_DEVICE_ID, days = 14) {
    if (USE_MOCK) return request(`${MOCK_BASE}/report-trend.json`)
    return request(url(`/report/trend?device_id=${deviceId}&days=${days}`))
  },

  /** GET /advice?device_id={id} */
  getAdvice(deviceId = DEMO_DEVICE_ID) {
    if (USE_MOCK) return request(`${MOCK_BASE}/advice.json`)
    return request(url(`/advice?device_id=${deviceId}`))
  },

  /** GET /device/{device_id}/status */
  getDeviceStatus(deviceId = DEMO_DEVICE_ID) {
    if (USE_MOCK) return request(`${MOCK_BASE}/device-status.json`)
    return request(url(`/device/${encodeURIComponent(deviceId)}/status`))
  },

  /**
   * POST /advice/{id}/feedback
   * body: { helpful: boolean, note?: string }   note 最长 255 字符
   * mock 阶段本地假装成功，保证「有用/没用」按钮可点、有反馈。
   */
  async postAdviceFeedback(adviceId, payload) {
    if (USE_MOCK) {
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
  getGroupOverview(date = null) {
    if (USE_MOCK) return request(`${MOCK_BASE}/group-overview.json`)
    const q = date ? `?date=${encodeURIComponent(date)}` : ''
    return request(url(`/group/overview${q}`))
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
