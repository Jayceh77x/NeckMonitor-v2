<script setup>
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { initChart } from '../echarts'
import { toMinutes, formatDuration } from '../utils/format'

/**
 * 24 小时柱状图 —— 每小时低头总时长
 * 数据来源：GET /report/daily 的 data.hourly = [{ hour, bad_s }]
 *
 * 单位处理：接口给的是「秒」，图上一律显示「分钟」，tooltip 显示精确到秒。
 * 数据本身不改，保证能和接口响应逐条对齐。
 *
 * 视觉约定：
 * · 柱体一律中性灰，**只有最差的那一个小时用琥珀色**。
 *   原来 24 根柱子全是蓝色渐变——每根都在喊，等于没有重点，
 *   而且渐变柱是「AI 生成的图」最典型的特征之一。
 * · 坐标轴刻度用等宽字体，读起来像仪表而不是网页。
 */
const props = defineProps({
  hourly: { type: Array, required: true },
  // 契约 data.worst_hour，用于高亮最差时段；缺省时从 hourly 自行取最大值
  worstHour: { type: Number, default: null }
})

/**
 * ECharts 走 canvas 渲染，不认 CSS 变量，颜色必须写实值。
 * 下面这几个值与 src/style.css 里的令牌一一对应，改主题时两边一起改。
 */
const C = {
  bar: '#676e77',
  barWorst: '#e0a94a',
  axis: '#676e77',
  split: '#2b3037',
  tipBg: '#1d2127',
  tipBorder: '#2b3037',
  tipText: '#e7e9ec'
}
const MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"

const chartEl = ref(null)
let chart = null
let ro = null

/** 根据容器宽度决定横轴标签密度，避免手机上 24 个标签糊成一片 */
function pickInterval(count, width) {
  const maxLabels = Math.max(3, Math.floor(width / 46))
  return Math.max(0, Math.ceil(count / maxLabels) - 1)
}

function renderChart() {
  const el = chartEl.value
  if (!el) return
  if (!chart) chart = initChart(el)
  if (!chart) return

  // 契约 3.2 的 hourly 示例是**稀疏数组**（只列了有低头记录的钟点），
  // 但本图定义就是「24 小时柱状图」。这里在展示层补齐 0–23 共 24 个桶，
  // 缺的钟点补 0——补的是「该小时没有低头记录」这一事实，不涉及新增字段。
  // 同一小时若返回多行则累加（后端按会话拆分时不会漏算）。
  const byHour = new Map()
  for (const d of props.hourly || []) {
    if (typeof d?.hour === 'number' && d.hour >= 0 && d.hour <= 23) {
      byHour.set(d.hour, (byHour.get(d.hour) || 0) + (d.bad_s || 0))
    }
  }
  const rows = Array.from({ length: 24 }, (_, h) => ({ hour: h, bad_s: byHour.get(h) || 0 }))
  const hours = rows.map((d) => String(d.hour))
  const minutes = rows.map((d) => toMinutes(d.bad_s))

  // 最差时段：优先用契约字段，没有就从数据里找
  let worst = props.worstHour
  if (worst == null && rows.length) {
    worst = rows.reduce((a, b) => (b.bad_s > a.bad_s ? b : a)).hour
  }
  const worstIndex = rows.findIndex((d) => d.hour === worst)

  chart.setOption(
    {
      grid: { left: 2, right: 8, top: 16, bottom: 2, containLabel: true },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(255,255,255,0.04)' } },
        confine: true,
        backgroundColor: C.tipBg,
        borderColor: C.tipBorder,
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: C.tipText, fontSize: 12 },
        formatter: (params) => {
          const p = params[0]
          if (!p) return ''
          const raw = rows[p.dataIndex]
          return `${raw.hour} 时　低头 ${formatDuration(raw?.bad_s ?? 0)}`
        }
      },
      xAxis: {
        type: 'category',
        data: hours,
        axisTick: { show: false },
        axisLabel: {
          interval: pickInterval(hours.length, chart.getWidth() || 320),
          fontSize: 10,
          fontFamily: MONO,
          color: C.axis,
          margin: 8
        },
        axisLine: { lineStyle: { color: C.split } }
      },
      yAxis: {
        type: 'value',
        axisLabel: { fontSize: 10, fontFamily: MONO, color: C.axis, margin: 6 },
        splitLine: { lineStyle: { color: C.split } },
        axisLine: { show: false }
      },
      series: [
        {
          type: 'bar',
          data: minutes.map((v, i) => ({
            value: v,
            itemStyle: {
              color: i === worstIndex && worstIndex >= 0 ? C.barWorst : C.bar,
              borderRadius: [2, 2, 0, 0]
            }
          })),
          barMaxWidth: 14,
          barCategoryGap: '42%',
          emphasis: { itemStyle: { color: C.barWorst } }
        }
      ]
    },
    // notMerge：切换数据时彻底重建，避免上一次的配置残留
    { notMerge: true }
  )
}

/** 首屏让出一帧再初始化图表，先把布局和骨架画出来，体感更快 */
let rafId = 0
function scheduleRender() {
  cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(() => renderChart())
}

onMounted(async () => {
  await nextTick()
  scheduleRender()
  // 用 ResizeObserver 替代 window.resize：侧栏展开、旋转屏、容器变化都能响应。
  // 注意要过滤 0 尺寸——切到群体视图时本组件被 v-show 隐藏，
  // 容器变成 0×0，此时 resize() 会把画布压成 0，切回来还得再等一次重绘。
  if (typeof ResizeObserver !== 'undefined' && chartEl.value) {
    ro = new ResizeObserver((entries) => {
      const box = entries[0]?.contentRect
      if (box && box.width > 0 && box.height > 0) chart && chart.resize()
    })
    ro.observe(chartEl.value)
  } else {
    window.addEventListener('resize', handleResize)
  }
})

function handleResize() {
  chart && chart.resize()
}

watch(
  () => [props.hourly, props.worstHour],
  () => scheduleRender()
)

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId)
  ro && ro.disconnect()
  window.removeEventListener('resize', handleResize)
  chart && chart.dispose()
  chart = null
})

// 供父组件在切回本页时强制重绘
defineExpose({ resize: () => chart && chart.resize() })
</script>

<template>
  <div ref="chartEl" class="chart" role="img" aria-label="24 小时低头时长柱状图"></div>
</template>

<style scoped>
.chart {
  width: 100%;
  height: 220px;
}
@media (min-width: 480px) {
  .chart {
    height: 240px;
  }
}
</style>
