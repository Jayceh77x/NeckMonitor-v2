<script setup>
import { ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { initChart } from '../echarts'
import { toMinutes, formatDuration, formatMinutesLabel } from '../utils/format'

/**
 * 14 天趋势折线 —— 每天低头总时长 + 一条基线参考线
 * 数据来源：GET /report/trend?device_id={id}&days=14
 *   data.series = [{ date, bad_total_s, risk_level }]
 *   data.baseline = { bad_total_s_mean, bad_total_s_std }
 *
 * ⚠️ 原实现漏注册 MarkLineComponent，基线参考线画不出来（setOption 不报错，静默失败）。
 *    现在由 src/echarts.js 统一注册。
 *
 * 视觉约定：折线本身用接近白色的中性色，全图唯一的彩色给基线参考线（琥珀）。
 * 原来折线下面压了一层蓝色渐变面积——那层渐变不承载任何信息，
 * 只是让画面「看起来丰富」，是典型的装饰性填充。
 */
const props = defineProps({
  series: { type: Array, required: true },
  baseline: { type: Object, required: true }
})

const RISK_LABEL = { 0: '良好', 1: '关注', 2: '预警', 3: '高风险' }

/**
 * canvas 不认 CSS 变量，颜色写实值；与 src/style.css 的令牌一一对应。
 */
const C = {
  line: '#e7e9ec',
  point: '#16191e',
  signal: '#e0a94a',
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

function pickInterval(count, width) {
  const maxLabels = Math.max(3, Math.floor(width / 52))
  return Math.max(0, Math.ceil(count / maxLabels) - 1)
}

function renderChart() {
  const el = chartEl.value
  if (!el) return
  if (!chart) chart = initChart(el)
  if (!chart) return

  const rows = props.series || []
  const dates = rows.map((d) => d.date.slice(5))
  const minutes = rows.map((d) => toMinutes(d.bad_total_s))
  const mean = props.baseline?.bad_total_s_mean
  const hasBaseline = typeof mean === 'number' && mean > 0

  // 基线参考线
  // ⚠️ markLine 的 yAxis 必须与 series 的 data 同单位。
  //    series 已由秒换算成分钟，这里也必须换算；
  //    若直接传秒（如 4788），会远超纵轴范围被裁掉，表现为「线不显示」。
  const markLine = hasBaseline
    ? {
        silent: true,
        symbol: 'none',
        lineStyle: { type: [4, 3], color: C.signal, width: 1 },
        label: {
          formatter: `基线 ${formatMinutesLabel(mean)}`,
          color: C.signal,
          fontSize: 10,
          fontFamily: MONO,
          position: 'insideStartTop'
        },
        data: [{ yAxis: toMinutes(mean) }]
      }
    : undefined

  chart.setOption(
    {
      grid: { left: 2, right: 12, top: 20, bottom: 2, containLabel: true },
      tooltip: {
        trigger: 'axis',
        confine: true,
        backgroundColor: C.tipBg,
        borderColor: C.tipBorder,
        borderWidth: 1,
        padding: [8, 10],
        textStyle: { color: C.tipText, fontSize: 12 },
        axisPointer: { lineStyle: { color: C.split, type: 'solid' } },
        formatter: (params) => {
          const p = params.find((x) => x.seriesType === 'line')
          if (!p) return ''
          const row = rows[p.dataIndex]
          const risk = RISK_LABEL[row?.risk_level] ?? '—'
          let extra = ''
          if (hasBaseline && row) {
            const dev = ((row.bad_total_s - mean) / mean) * 100
            const sign = dev >= 0 ? '+' : '−'
            extra = `\n较基线 ${sign}${Math.abs(dev).toFixed(1)}%`
          }
          return `${row?.date ?? p.axisValue}\n低头 ${formatDuration(
            row?.bad_total_s ?? 0
          )}\n风险 ${risk}${extra}`
        }
      },
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisTick: { show: false },
        axisLabel: {
          interval: pickInterval(dates.length, chart.getWidth() || 320),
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
        axisLine: { show: false },
        // 让基线不贴边，留出上下呼吸空间
        scale: true
      },
      series: [
        {
          type: 'line',
          data: minutes,
          smooth: 0.25,
          symbol: 'circle',
          symbolSize: 4,
          showSymbol: dates.length <= 14,
          lineStyle: { width: 1.5, color: C.line },
          itemStyle: { color: C.line, borderColor: C.point, borderWidth: 1.5 },
          emphasis: { scale: 1.6, itemStyle: { color: C.signal } },
          markLine
        }
      ]
    },
    { notMerge: true }
  )
}

let rafId = 0
function scheduleRender() {
  cancelAnimationFrame(rafId)
  rafId = requestAnimationFrame(() => renderChart())
}

onMounted(async () => {
  await nextTick()
  scheduleRender()
  // 过滤 0 尺寸：切到群体视图时组件被 v-show 隐藏，容器变 0×0，
  // 此时 resize() 会把画布压成 0，切回来需要等下一次重绘才恢复。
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
  () => [props.series, props.baseline],
  () => scheduleRender()
)

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId)
  ro && ro.disconnect()
  window.removeEventListener('resize', handleResize)
  chart && chart.dispose()
  chart = null
})

defineExpose({ resize: () => chart && chart.resize() })
</script>

<template>
  <div ref="chartEl" class="chart" role="img" aria-label="14 天低头时长趋势折线图"></div>
</template>

<style scoped>
.chart {
  width: 100%;
  height: 240px;
}
@media (min-width: 480px) {
  .chart {
    height: 260px;
  }
}
</style>
