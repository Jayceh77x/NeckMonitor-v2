import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'
import test from 'node:test'
import { ref, computed, reactive, watch, nextTick } from 'vue'
import * as format from '../src/utils/format.js'

process.env.TZ = 'UTC'
const ROOT = fileURLToPath(new URL('..', import.meta.url))
const read = path => readFileSync(resolve(ROOT, ...path.split('\\')), 'utf8')
const script = source => source.split('<script setup>')[1].split('</script>')[0]
  .replace(/^import .*$/gm, '').replaceAll('import.meta.env.VITE_REVIEW_URL', 'undefined')
const flush = () => new Promise(resolve => setImmediate(resolve))

function eventDocument(initial = 'visible') {
  const listeners = new Set()
  return {
    visibilityState: initial,
    addEventListener(type, callback) { if (type === 'visibilitychange') listeners.add(callback) },
    removeEventListener(type, callback) { if (type === 'visibilitychange') listeners.delete(callback) },
    emitVisibilityChange() { for (const callback of [...listeners]) callback() },
    get listenerCount() { return listeners.size }
  }
}

test('actual samples reject null, non-finite and negative seconds', () => {
  const invalid = [
    null, undefined, {},
    { total_s: null, bad_s: 0 }, { total_s: 60, bad_s: null },
    { total_s: NaN, bad_s: 0 }, { total_s: Infinity, bad_s: 0 },
    { total_s: 60, bad_s: NaN }, { total_s: 60, bad_s: Infinity },
    { total_s: -1, bad_s: 0 }, { total_s: 60, bad_s: -1 },
    { total_s: 0, bad_total_s: null, bad_s: 0 }
  ]
  for (const sample of invalid) assert.equal(format.isComparableSample(sample), false)
  assert.equal(format.isComparableSample({ total_s: 0, bad_s: 0 }), true)
  assert.equal(format.isComparableSample({ total_s: 60, bad_s: 0 }), true)
})

test('duration carries rounded minutes into hours and clock is fixed to UTC+8', () => {
  assert.equal(format.formatDuration(3599), '1 小时')
  assert.equal(format.formatDuration(7199), '2 小时')
  assert.equal(format.formatClock('2026-12-13T16:30:35Z'), '00:30')
  assert.equal(format.formatDateTimeCN?.(Date.parse('2026-12-13T16:30:35Z')), '2026-12-14 00:30:35')
})

test('advice feedback resets by advice_id and ignores an obsolete in-flight completion', async () => {
  let release
  const emitted = []
  const props = reactive({
    advice: { advice_id: 'A', advice_type: 'posture_reminder' },
    submitFn: id => id === 'A' ? new Promise(resolve => { release = resolve }) : Promise.resolve()
  })
  const context = vm.createContext({
    ref, computed, watch, nextTick, defineProps: () => props,
    defineEmits: () => (...args) => emitted.push(args), console
  })
  vm.runInContext(script(read('src\\components\\AdviceCard.vue'))
    + '\nglobalThis.view = { status, picked, note, submit }', context)
  const { view } = context
  view.note.value = 'A 的备注'
  const pending = view.submit(true)
  props.advice = { advice_id: 'B', advice_type: 'break_suggestion' }
  await nextTick()
  const afterSwitch = { status: view.status.value, picked: view.picked.value, note: view.note.value }
  release()
  await pending
  assert.deepEqual(afterSwitch, { status: 'idle', picked: null, note: '' })
  assert.deepEqual({ status: view.status.value, picked: view.picked.value, emitted: emitted.length },
    { status: 'idle', picked: null, emitted: 0 })
})

test('ECharts registers markPoint', () => {
  const source = read('src\\echarts.js')
  assert.match(source, /MarkPointComponent/)
  assert.match(source, /echarts\.use\(\[[\s\S]*MarkPointComponent/)
})

function hourlyHarness(worstHour = null) {
  const options = []
  let exposed
  const props = reactive({ hourly: [{ hour: 1, bad_s: 30 }, { hour: 2, bad_s: 60 }], worstHour })
  const chart = {
    setOption: option => options.push(option), getWidth: () => 320,
    resize: () => {}, dispose: () => {}
  }
  const context = vm.createContext({
    ref, watch, nextTick, defineProps: () => props, defineExpose: value => { exposed = value },
    onMounted: () => {}, onBeforeUnmount: () => {}, initChart: el => el.clientWidth && el.clientHeight ? chart : null,
    formatDuration: format.formatDuration, requestAnimationFrame: callback => { callback(); return 1 },
    cancelAnimationFrame: () => {}, ResizeObserver: undefined,
    window: { addEventListener: () => {}, removeEventListener: () => {} }, console
  })
  vm.runInContext(script(read('src\\components\\HourlyBarChart.vue'))
    + '\nglobalThis.view = { chartEl, renderChart }', context)
  return { view: context.view, exposed, options, props }
}

test('hourly chart recovers when a hidden container becomes visible', () => {
  const h = hourlyHarness()
  h.view.chartEl.value = { clientWidth: 0, clientHeight: 0 }
  h.view.renderChart()
  h.view.chartEl.value = { clientWidth: 320, clientHeight: 220 }
  h.exposed.resize()
  assert.equal(h.options.length, 1)
})

test('hourly chart applies data updated while hidden', async () => {
  const h = hourlyHarness(1)
  h.view.chartEl.value = { clientWidth: 320, clientHeight: 220 }
  h.view.renderChart()
  h.view.chartEl.value = { clientWidth: 0, clientHeight: 0 }
  h.props.hourly = [{ hour: 1, bad_s: 99 }]
  await nextTick()
  h.view.chartEl.value = { clientWidth: 320, clientHeight: 220 }
  h.exposed.resize()
  assert.equal(h.options.length, 2)
  assert.equal(h.options.at(-1).series[0].data[1].value, 99)
})

test('worst_hour=null never synthesizes a highlighted hour', () => {
  const h = hourlyHarness(null)
  h.view.chartEl.value = { clientWidth: 320, clientHeight: 220 }
  h.view.renderChart()
  const colors = h.options[0].series[0].data.map(item => item.itemStyle.color)
  assert.equal(colors.filter(color => color === '#b67522').length, 0)
})

async function settleAll(tasks) {
  const entries = Object.entries(tasks)
  const results = await Promise.allSettled(entries.map(([, promise]) => promise))
  const data = {}
  const errors = {}
  results.forEach((result, index) => {
    const key = entries[index][0]
    if (result.status === 'fulfilled') data[key] = result.value
    else errors[key] = result.reason?.message || '加载失败'
  })
  return { data, errors }
}

function personalHarness(report = { total_s: 60, bad_total_s: 15, bad_ratio: 0.25, risk_level: 0 }) {
  let mounted
  let dispose
  let tick
  let calls = 0
  let cleared = false
  let current = report
  let currentTrend = { series: [], points: [] }
  let currentDevice = { latest_ts: Date.now() / 1000, latest_posture_class: 2, online: true }
  const props = reactive({ isMock: false, active: true })
  const document = eventDocument()
  const api = {
    getDaily: async () => { calls++; return current },
    getTrend: async () => { calls++; return currentTrend },
    getAdvice: async () => { calls++; return {} },
    getDeviceStatus: async () => { calls++; return currentDevice }
  }
  const context = vm.createContext({
    ref, computed, watch, defineProps: () => props, onMounted: callback => { mounted = callback },
    onBeforeUnmount: callback => { dispose = callback },
    setInterval: callback => { tick = callback; return 1 }, clearInterval: () => { cleared = true },
    createApi: () => api, settleAll, CLOUD_READ_ONLY: false, LOCAL_AI: false, LEGACY_CLOUD_ANALYSIS: false,
    DEVICE_ID: 'review-device', REPORT_DATE: '', LOCAL_AI_SOURCE_LABEL: '', analyzeCloudDaily: async () => '',
    formatDateTimeCN: format.formatDateTimeCN, formatDateCN: format.formatDateCN,
    isComparableSample: format.isComparableSample, Date, document, console
  })
  vm.runInContext(script(read('src\\components\\PersonalView.vue'))
    + '\nglobalThis.view = { loadAll, daily, trend, ratio, dataState, periodRatio,'
    + ' periodIncomparable, trendInfo }', context)
  return {
    view: context.view, props, document, mounted: () => mounted(), tick: () => tick(),
    unmount: () => dispose(), get calls() { return calls }, get cleared() { return cleared },
    set report(value) { current = value }, set device(value) { currentDevice = value },
    set trendData(value) { currentTrend = value }
  }
}

test('personal polling pauses for an inactive view or hidden document', async () => {
  const h = personalHarness()
  await h.mounted()
  await flush()
  const initial = h.calls
  await h.tick()
  await flush()
  assert.equal(h.calls, initial + 4)
  h.props.active = false
  await h.tick()
  await flush()
  assert.equal(h.calls, initial + 4)
  h.props.active = true
  h.document.visibilityState = 'hidden'
  await h.tick()
  await flush()
  assert.equal(h.calls, initial + 4)
})

test('App supplies active visibility to the persistent personal view', () => {
  assert.match(read('src\\App.vue'), /PersonalView[\s\S]*:active="activeTab === 'personal'"/)
})

test('incomparable daily totals never produce a percentage or safe state', async () => {
  const h = personalHarness({ total_s: 60, bad_total_s: 120, bad_ratio: 2, risk_level: 0 })
  await h.view.loadAll()
  assert.deepEqual({ state: h.view.dataState.value, ratio: h.view.ratio.value },
    { state: '数据不可比', ratio: null })
  h.report = { total_s: 0, bad_total_s: 15, bad_ratio: null, risk_level: 0 }
  await h.view.loadAll()
  assert.equal(h.view.dataState.value, '数据不可比')
})

test('normal today with an invalid historical point suppresses trendInfo', async () => {
  const h = personalHarness()
  h.trendData = { trend: 'improving', series: [], points: [{ total_s: 60, bad_s: 0 }] }
  await h.view.loadAll()
  assert.equal(h.view.trendInfo.value?.text, '改善中')
  h.trendData = {
    trend: 'improving', series: [],
    points: [{ total_s: 60, bad_s: 0 }, { total_s: 0, bad_s: 5 }]
  }
  await h.view.loadAll()
  assert.equal(h.view.dataState.value, '良好')
  assert.equal(h.view.periodIncomparable.value, true)
  assert.equal(h.view.trendInfo.value, null)
})

test('personal defers inactive first load, resumes on active, and cleans up', async () => {
  const h = personalHarness()
  h.props.active = false
  await h.mounted()
  await flush()
  assert.equal(h.calls, 0)
  h.props.active = true
  await nextTick()
  await flush()
  assert.equal(h.calls, 4)
  h.unmount()
  assert.equal(h.cleared, true)
  assert.equal(h.document.listenerCount, 0)
})

test('personal defers hidden first load, resumes on visibility, and cleans up', async () => {
  const h = personalHarness()
  h.document.visibilityState = 'hidden'
  await h.mounted()
  await flush()
  assert.equal(h.calls, 0)
  h.document.visibilityState = 'visible'
  h.document.emitVisibilityChange()
  await flush()
  assert.equal(h.calls, 4)
  h.unmount()
  assert.equal(h.cleared, true)
  assert.equal(h.document.listenerCount, 0)
})

function groupHarness(initialItems = []) {
  let mounted
  let dispose
  let tick
  let calls = 0
  let cleared = false
  const document = eventDocument()
  const context = vm.createContext({
    ref, computed, defineProps: () => ({ isMock: false }), onMounted: callback => { mounted = callback },
    onBeforeUnmount: callback => { dispose = callback },
    setInterval: callback => { tick = callback; return 1 }, clearInterval: () => { cleared = true },
    createApi: () => ({
      getGroupOverview: async () => { calls++; return { date: '2026-12-14', items: initialItems } }
    }),
    BAD_RATIO_THRESHOLDS: [0.15, 0.3, 0.5], LOCAL_AI: false, LOCAL_AI_SOURCE_LABEL: '',
    formatDuration: format.formatDuration, formatDateCN: format.formatDateCN,
    isComparableSample: format.isComparableSample, formatOnlineStatus: format.formatOnlineStatus, document, console
  })
  vm.runInContext(script(read('src\\components\\GroupView.vue'))
    + '\nglobalThis.view = { load, items, ratioText, barWidth }', context)
  return {
    view: context.view, document, mounted: () => mounted(), tick: () => tick(), unmount: () => dispose(),
    get calls() { return calls }, get cleared() { return cleared }
  }
}

test('group view polls only while its document is visible', async () => {
  const h = groupHarness()
  await h.mounted()
  await flush()
  const initial = h.calls
  await h.tick()
  await flush()
  assert.equal(h.calls, initial + 1)
  h.document.visibilityState = 'hidden'
  await h.tick()
  await flush()
  assert.equal(h.calls, initial + 1)
})

test('group ranks comparable rows consecutively and moves invalid rows last', async () => {
  const h = groupHarness([
    { device_id: 'bad-null', rank: 1, total_s: null, bad_s: 5, bad_ratio: null, online: null },
    { device_id: 'ok-a', rank: 8, total_s: 100, bad_s: 10, bad_ratio: 0.1, online: true },
    { device_id: 'bad-negative', rank: 2, total_s: -1, bad_s: 0, bad_ratio: 0, online: false },
    { device_id: 'ok-b', rank: 9, total_s: 100, bad_s: 20, bad_ratio: 0.2, online: true }
  ])
  await h.view.load()
  const actual = Array.from(h.view.items.value, item => [
    item.device_id, item.displayRank ?? null, item.total_s, item.bad_s
  ])
  assert.deepEqual(actual, [
    ['ok-a', 1, 100, 10], ['ok-b', 2, 100, 20],
    ['bad-null', null, null, 5], ['bad-negative', null, -1, 0]
  ])
  assert.match(read('src\\components\\GroupView.vue'), /worst: i === 0 && isComparableSample/)
})

test('group defers hidden first load, resumes on visibility, and cleans up', async () => {
  const h = groupHarness()
  h.document.visibilityState = 'hidden'
  await h.mounted()
  await flush()
  assert.equal(h.calls, 0)
  h.document.visibilityState = 'visible'
  h.document.emitVisibilityChange()
  await flush()
  assert.equal(h.calls, 1)
  h.unmount()
  assert.equal(h.cleared, true)
  assert.equal(h.document.listenerCount, 0)
})

function localAiLifecycleHarness() {
  let mounted
  let dispose
  let tick
  let reportCalls = 0
  let baselineCalls = 0
  let cleared = false
  const props = reactive({ reportDate: '', active: true })
  const document = eventDocument()
  const context = vm.createContext({
    ref, computed, watch, defineProps: () => props, defineEmits: () => () => {},
    onMounted: callback => { mounted = callback }, onBeforeUnmount: callback => { dispose = callback },
    setInterval: callback => { tick = callback; return 1 }, clearInterval: () => { cleared = true },
    createLocalAiApi: () => ({
      reports: async () => { reportCalls++; return { reports: [], model_mode: 'off' } },
      baseline: async () => { baselineCalls++; return { baseline: null, trend: null } }
    }),
    DEPLOYED_DASHBOARD: false, DEVICE_ID: 'review-device', LOCAL_AI_SOURCE_LABEL: '', document, console
  })
  vm.runInContext(script(read('src\\components\\LocalAiPanel.vue')), context)
  return {
    props, document, mounted: () => mounted(), tick: () => tick(), unmount: () => dispose(),
    get reportCalls() { return reportCalls }, get baselineCalls() { return baselineCalls },
    get cleared() { return cleared }
  }
}

test('AI defers inactive first loads, resumes on active, and cleans up', async () => {
  const h = localAiLifecycleHarness()
  h.props.active = false
  await h.mounted()
  await flush()
  assert.deepEqual([h.reportCalls, h.baselineCalls], [0, 0])
  h.props.active = true
  await nextTick()
  await flush()
  assert.deepEqual([h.reportCalls, h.baselineCalls], [1, 1])
  h.unmount()
  assert.equal(h.cleared, true)
  assert.equal(h.document.listenerCount, 0)
})

test('AI defers hidden first loads, resumes on visibility, and cleans up', async () => {
  const h = localAiLifecycleHarness()
  h.document.visibilityState = 'hidden'
  await h.mounted()
  await flush()
  assert.deepEqual([h.reportCalls, h.baselineCalls], [0, 0])
  h.document.visibilityState = 'visible'
  h.document.emitVisibilityChange()
  await flush()
  assert.deepEqual([h.reportCalls, h.baselineCalls], [1, 1])
  h.unmount()
  assert.equal(h.cleared, true)
  assert.equal(h.document.listenerCount, 0)
})

test('nested AI polling pauses for an inactive personal view or hidden document', async () => {
  let mounted
  let tick
  let calls = 0
  const props = reactive({ reportDate: '', active: true })
  const document = { visibilityState: 'visible' }
  const context = vm.createContext({
    ref, computed, watch, defineProps: () => props, defineEmits: () => () => {},
    onMounted: callback => { mounted = callback }, onBeforeUnmount: () => {},
    setInterval: callback => { tick = callback; return 1 }, clearInterval: () => {},
    createLocalAiApi: () => ({
      reports: async () => { calls++; return { reports: [], model_mode: 'off' } },
      baseline: async () => ({ baseline: null, trend: null })
    }),
    DEPLOYED_DASHBOARD: false, DEVICE_ID: 'review-device', LOCAL_AI_SOURCE_LABEL: '', document, console
  })
  vm.runInContext(script(read('src\\components\\LocalAiPanel.vue')), context)
  await mounted()
  await flush()
  const initial = calls
  await tick()
  await flush()
  assert.equal(calls, initial + 1)
  props.active = false
  await tick()
  await flush()
  assert.equal(calls, initial + 1)
  props.active = true
  document.visibilityState = 'hidden'
  await tick()
  await flush()
  assert.equal(calls, initial + 1)
})

test('group anomaly denominators are incomparable instead of 200 percent', () => {
  const h = groupHarness()
  assert.equal(h.view.ratioText(2, { total_s: 60, bad_s: 120 }), '数据不可比')
  assert.equal(h.view.ratioText(null, { total_s: 0, bad_s: 15 }), '数据不可比')
  assert.equal(h.view.ratioText(0.25, { total_s: 60, bad_s: 15 }), '25.0%')
})

function trendHarness(series, points) {
  const options = []
  const props = reactive({ series, points, baseline: {}, anomalyDates: [] })
  const chart = {
    setOption: option => options.push(option), getWidth: () => 320, resize: () => {}, dispose: () => {},
    getZr: () => ({ on: () => {}, off: () => {} })
  }
  const context = vm.createContext({
    ref, computed, watch, nextTick, defineProps: () => props, defineExpose: () => {},
    onMounted: () => {}, onBeforeUnmount: () => {}, initChart: () => chart,
    formatDuration: format.formatDuration, isComparableSample: format.isComparableSample,
    requestAnimationFrame: callback => { callback(); return 1 }, cancelAnimationFrame: () => {}, console
  })
  vm.runInContext(script(read('src\\components\\TrendLineChart.vue'))
    + '\nglobalThis.view = { chartEl, renderChart, activeRatio }', context)
  context.view.chartEl.value = { clientWidth: 320, clientHeight: 240 }
  return { options, view: context.view }
}

test('trend retains a bad increment with zero coverage and marks it incomparable', () => {
  const h = trendHarness(
    [{ date: '2026-12-14', bad_total_s: 15, risk_level: 0 }],
    [{ date: '2026-12-14', total_s: 0, bad_s: 15, bad_ratio: null }]
  )
  h.view.renderChart()
  assert.deepEqual({ value: h.options[0].series[0].data[0], ratio: h.view.activeRatio.value },
    { value: 15, ratio: '数据不可比' })
})

test('valid series-only trend keeps its explicit compatibility path', () => {
  const h = trendHarness([{ date: '2026-12-14', bad_total_s: 15, risk_level: 0 }], [])
  h.view.renderChart()
  assert.equal(h.options[0].series[0].data[0], 15)
  const tooltip = h.options[0].tooltip.formatter([{ dataIndex: 0 }])
  assert.match(tooltip, /姿态风险 · 良好/)
})

test('deployment copy and AI evidence are neutral and device-scoped', () => {
  assert.match(read('src\\api.js'), /ECS·授权设备快照/)
  const source = read('src\\components\\LocalAiPanel.vue')
  assert.match(source, /相邻上报覆盖/)
  assert.match(source, /固件[\s\S]*有效数据[\s\S]*额度[\s\S]*出站/)
  assert.match(source, /v-if="showVerifiedWindow"/)
  const props = reactive({ reportDate: '2026-12-14' })
  const make = deviceId => {
    const context = vm.createContext({
      ref, computed, watch, defineProps: () => props, defineEmits: () => () => {},
      onMounted: () => {}, onBeforeUnmount: () => {}, createLocalAiApi: () => ({}),
      DEPLOYED_DASHBOARD: true, DEVICE_ID: deviceId, LOCAL_AI_SOURCE_LABEL: 'ECS·授权设备快照', console
    })
    vm.runInContext(script(source)
      + '\nglobalThis.visible = typeof showVerifiedWindow === "undefined" ? null : showVerifiedWindow', context)
    return context.visible?.value ?? context.visible
  }
  assert.equal(make('other-device'), false)
  assert.equal(make('neck-001'), true)
})

test('null online state is unknown in both device and group presentations', () => {
  assert.equal(format.formatOnlineStatus?.(null), '未知')
  assert.equal(format.formatOnlineStatus?.(false), '离线')
  assert.equal(format.formatOnlineStatus?.(true), '在线')
  assert.match(read('src\\components\\DeviceStatusCard.vue'), /formatOnlineStatus/)
  assert.match(read('src\\components\\GroupView.vue'), /formatOnlineStatus/)
})

test('event and reception timestamps have explicit UTC+8 semantics', () => {
  const source = read('src\\components\\PersonalView.vue')
  assert.match(source, /事件时间[^<]*UTC\+8/)
  assert.match(source, /接收时间[^<]*UTC\+8/)
  assert.match(read('src\\components\\DeviceStatusCard.vue'), /接收时间（UTC\+8）/)
})

test('fresh reception does not mark an old backfilled event as stale', async () => {
  const h = personalHarness()
  await h.view.loadAll()
  h.device = {
    latest_ts: Date.now() / 1000 - 3600,
    last_seen: new Date().toISOString(),
    latest_posture_class: 2,
    online: true
  }
  await h.view.loadAll()
  assert.notEqual(h.view.dataState.value, '上报已过期')
})
