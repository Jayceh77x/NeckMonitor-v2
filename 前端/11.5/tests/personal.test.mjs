import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import test from 'node:test'
import { ref, computed, watch } from 'vue'
import { formatDateTimeCN, isComparableSample } from '../src/utils/format.js'

const apiSource = readFileSync(new URL('../src/api.js', import.meta.url), 'utf8')
function apiContext(env, fetch, search = '') {
  const context = vm.createContext({ env, fetch, location: { search }, AbortController, URLSearchParams, setTimeout, clearTimeout })
  vm.runInContext(apiSource.replaceAll('import.meta.env', 'env').replaceAll('export ', '') +
    '\nglobalThis.result = { createApi, createLocalAiApi, api: createApi(DEFAULT_MOCK), isMock: DEFAULT_MOCK, DEVICE_ID, settleAll }', context)
  return context.result
}

test('explicit demo; missing API never silently reads samples', async () => {
  let calls = []
  const fetch = async url => { calls.push(url); return { ok: true, json: async () => ({ code: 0, data: {} }) } }
  const missing = apiContext({}, fetch)
  await assert.rejects(missing.api.getDaily(), /VITE_DEVICE_ID/)
  await assert.rejects(missing.api.getGroupOverview(), /VITE_API_BASE/)
  assert.deepEqual(calls, [])
  const demo = apiContext({ VITE_DEMO_MODE: 'true' }, fetch)
  await demo.api.getDaily()
  assert.equal(demo.isMock, true)
  assert.deepEqual(calls, ['/mock/report-daily.json'])
})

test('production uses the protected same-origin API and ignores sample defaults', async () => {
  const calls = []
  const client = apiContext({
    VITE_API_BASE: '/review/dashboard', VITE_DEVICE_ID: 'neck-001', VITE_DEMO_MODE: 'true'
  }, async (url, options) => {
    calls.push([url, options.method, options.headers?.['X-Local-AI']])
    return { ok: true, json: async () => ({ code: 0, data: {} }) }
  }, '?date=2026-12-14')
  assert.equal(client.isMock, false)
  const ai = client.createLocalAiApi()
  await client.api.getDaily()
  await ai.reports()
  await ai.analyze({ kind: 'session', start_ts: 1000, end_ts: 2000 })
  assert.deepEqual(calls, [
    ['/review/dashboard/api/v1/report/daily?device_id=neck-001&date=2026-12-14', 'GET', undefined],
    ['/review/dashboard/api/local/ai/neck-001/reports', 'GET', undefined],
    ['/review/dashboard/api/local/ai/neck-001/analyze', 'POST', '1']
  ])
})

test('unconfigured personal requests settle as visible errors', async () => {
  const client = apiContext({}, async () => { throw new Error('unexpected fetch') })
  const result = await client.settleAll({ daily: client.api.getDaily(), trend: client.api.getTrend(),
    advice: client.api.getAdvice(), device: client.api.getDeviceStatus() })
  assert.equal(Object.keys(result.errors).length, 4)
  assert.equal(Object.keys(result.data).length, 0)
})

test('trend summary uses pooled seconds and distinguishes missing from zero coverage', async () => {
  const data = { days: 3, points: [{ total_s: 60, bad_s: 30 }, { total_s: 540, bad_s: 30 },
    { total_s: 0, bad_s: 0 }] }
  const client = apiContext({ VITE_API_BASE: 'http://localhost', VITE_DEVICE_ID: 'test' },
    async () => ({ ok: true, json: async () => ({ code: 0, data }) }))
  const summary = async () => (await client.api.getTrend('test', data.days)).periodSummary
  assert.deepEqual({ ...await summary() }, { monitoredDays: 2, totalSeconds: 600, badSeconds: 60, badRatio: 0.1 })
  data.points = [{ total_s: 0, bad_s: 0 }]
  assert.equal(await summary(), null)
  data.days = 1
  assert.deepEqual({ ...await summary() }, { monitoredDays: 0, totalSeconds: 0, badSeconds: 0, badRatio: null })
  data.points = [null]
  assert.equal(await summary(), null)
})

test('configured device is encoded; API failure never falls back', async () => {
  const calls = []
  const client = apiContext({ VITE_API_BASE: 'http://offline.invalid/', VITE_DEVICE_ID: 'smoke &1' }, async url => {
    calls.push(url)
    throw new Error('disconnected')
  })
  await assert.rejects(client.api.getDaily(), /disconnected/)
  assert.equal(client.isMock, false)
  assert.deepEqual(calls, ['http://offline.invalid/api/v1/report/daily?device_id=smoke+%261'])
})

test('cloud and sample clients keep separate sources across an overlapping switch', async () => {
  const calls = []
  const context = apiContext({ VITE_API_BASE: '/cloud', VITE_DEVICE_ID: 'neck-001', VITE_REPORT_DATE: '2026-12-14' },
    async url => {
      calls.push(url)
      return { ok: true, json: async () => ({ code: 0, data: {} }) }
    })
  const cloud = context.createApi(false)
  const sample = context.createApi(true)
  await Promise.all([cloud.getDaily(), sample.getDaily(), sample.getGroupOverview(), cloud.getGroupOverview()])
  assert.deepEqual(calls, [
    '/cloud/api/v1/report/daily?device_id=neck-001&date=2026-12-14',
    '/mock/report-daily.json',
    '/mock/group-overview.json',
    '/cloud/api/v1/group/overview?date=2026-12-14'
  ])
})

const source = readFileSync(new URL('../src/components/PersonalView.vue', import.meta.url), 'utf8')
function personal() {
  let fail = false
  let total = 60
  let status = { latest_ts: Date.now() / 1000, latest_posture_class: 2 }
  let tick, unmount, cleared = false
  const client = apiContext({}, async () => {})
  const resolve = value => fail ? Promise.reject(new Error('disconnected')) : Promise.resolve(value)
  const context = vm.createContext({
    ref, computed, watch, Date,
    defineProps: () => ({ isMock: false }),
    CLOUD_READ_ONLY: false, LOCAL_AI: false, DEVICE_ID: 'smoke-iotda',
    settleAll: client.settleAll,
    createApi: () => ({
      getDaily: () => resolve({ total_s: total, bad_total_s: 0, bad_s: 0, bad_ratio: 0, risk_level: 0 }),
      getTrend: () => resolve({}), getAdvice: () => resolve({}), getDeviceStatus: () => resolve(status)
    }),
    onMounted: () => {}, onBeforeUnmount: callback => { unmount = callback },
    setInterval: callback => { tick = callback; return 1 }, clearInterval: () => { cleared = true },
    formatDateCN: x => x, formatDateTimeCN, isComparableSample,
  })
  vm.runInContext(source.split('<script setup>')[1].split('</script>')[0]
    .replace(/^import .*$/gm, '').replace('import.meta.env.VITE_REVIEW_URL', 'undefined') + '\nglobalThis.view = { loadAll, daily, device, monitored, headDown, ratio, dataState, now, updatedAt, partialErrors }', context)
  return { view: context.view, setFail: x => { fail = x }, setTotal: x => { total = x },
    setStatus: x => { status = x }, unmount: () => unmount(), get cleared() { return cleared } }
}

test('no data / not worn / expired / zero effective wear are distinct', async () => {
  const p = personal(), v = p.view
  assert.equal(v.dataState.value, '读取中')
  await v.loadAll()
  assert.equal(v.dataState.value, '良好')
  p.setTotal(0)
  await v.loadAll()
  assert.equal(v.dataState.value, '无有效佩戴')
  p.setStatus({ latest_ts: Date.now() / 1000, latest_posture_class: 3 })
  await v.loadAll()
  assert.equal(v.dataState.value, '当前未佩戴')
  v.now.value += 301000
  assert.equal(v.dataState.value, '上报已过期')
  p.setStatus({ latest_ts: null })
  await v.loadAll()
  assert.equal(v.dataState.value, '尚无上报')
})

test('new report refreshes without remount; failure retains values and read timestamps', async () => {
  const p = personal(), v = p.view
  await v.loadAll()
  p.setTotal(120)
  await v.loadAll()
  assert.equal(v.daily.value.total_s, 120)
  const saved = v.daily.value, stamp = v.updatedAt.value.daily
  p.setFail(true)
  await v.loadAll()
  assert.equal(v.daily.value, saved)
  assert.equal(v.updatedAt.value.daily, stamp)
  assert.equal(Object.keys(v.partialErrors.value).length, 4)
  assert.equal(v.dataState.value, '日报更新失败 · 保留值')
  p.setFail(false)
  p.setTotal(180)
  await v.loadAll()
  assert.equal(v.daily.value.total_s, 180)
  p.unmount()
  assert.equal(p.cleared, true)
})

test('template identifies API provenance and successful read times', () => {
  assert.match(source, /云端库内日报/)
  assert.match(source, /最近成功读取/)
  assert.match(source, /15000/)
})

test('personal demo totals, chart series and timestamp agree', () => {
  const fixture = name => JSON.parse(readFileSync(new URL(`../public/mock/${name}.json`, import.meta.url), 'utf8')).data
  const daily = fixture('report-daily')
  const device = fixture('device-status')
  const trend = fixture('report-trend')
  assert.equal(daily.total_s, 60)
  assert.equal(daily.hourly.reduce((sum, row) => sum + row.bad_s, 0), 15)
  assert.equal(daily.bad_total_s, 15)
  assert.equal(daily.bad_ratio, .25)
  assert.equal(daily.device_id, device.device_id)
  assert.equal(daily.date, device.last_seen.slice(0, 10))
  assert.equal(device.latest_ts * 1000, Date.parse(device.last_seen))
  assert.equal(trend.series.at(-1).bad_total_s, daily.bad_total_s)
  assert.equal(trend.points.at(-1).total_s, daily.total_s)
})
