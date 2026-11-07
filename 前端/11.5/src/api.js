/**
 * 数据访问层
 *
 * 现在（11/08 静态交付阶段）：读 public/mock/*.json 本地文件，字段严格照抄契约。
 * 11/17 那周接真数据时：只改环境变量，业务代码零改动。
 *
 * 接真接口的做法：
 *   1. 在项目根目录建 .env.local，写 VITE_API_BASE=http://<EIP>:8080
 *   2. 重启 dev server / 重新 build
 * 之后本文件所有请求会自动走真实 REST，mock 分支整体失效。
 *
 * ⚠️ 契约红线（接口契约 6.3 节）：C 不改字段、不猜字段名。
 *    契约里没定义的 GET /group/overview，这里显式返回 null，不编造结构。
 */

const API_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
const USE_MOCK = !API_BASE
const MOCK_BASE = '/mock'
const TIMEOUT_MS = 8000

// 演示用的固定设备 ID。契约 v1.3 起报告类接口一律按 device_id 查询——本项目无登录体系，
// device_id 是唯一可用键，因此不再保留 DEMO_USER_ID。
export const DEMO_DEVICE_ID = '65a1b2c3d4e5f6a7b8c9d0e1_esp32c3'

export const isMock = USE_MOCK

/** 契约统一响应包 { code, msg, data } 的解包 */
function unwrap(json) {
  if (json == null || typeof json !== 'object') {
    throw new Error('响应不是合法 JSON 对象')
  }
  // 真实后端一定带 code；mock 文件也带了，保持一致
  if (json.code !== 0) {
    throw new Error(`接口错误 code=${json.code}：${json.msg || '未知错误'}`)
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

    if (!resp.ok) {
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
   * body: { helpful: boolean, note?: string }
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
   * GET /group/overview
   * ⚠️ 契约只登记了接口名，未定义返回结构。
   * 按契约 6.3「缺字段就在群里要，由 A 改契约」，这里不猜、不编，直接返回 null。
   * A 补完结构后，在此处补一行 request() 即可。
   */
  async getGroupOverview() {
    return null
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
