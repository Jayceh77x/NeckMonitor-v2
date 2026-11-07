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
 */
const props = defineProps({
  series: { type: Array, required: true },
  baseline: { type: Object, required: true }
})

const RISK_LABEL = { 0: '良好', 1: '关注', 2: '预警', 3: '高风险' }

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
  //    若直接传秒（如 4788），会远超纵轴 0–90 的范围被裁掉，表现为「线不显示」。
  const markLine = hasBaseline
    ? {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dashed', color: '#f59e0b', width: 1 },
        label: {
          formatter: `基线 ${formatMinutesLabel(mean)}`,
          color: '#f59e0b',
          fontSize: 10,
          position: 'insideStartTop'
        },
        data: [{ yAxis: toMinutes(mean) }]
      }
    : undefined

  chart.setOption(
    {
      grid: { left: 6, right: 12, top: 26, bottom: 4, containLabel: true },
      tooltip: {
        trigger: 'axis',
        confine: true,
        backgroundColor: 'rgba(15,23,42,0.95)',
        borderColor: '#334155',
        textStyle: { color: '#e2e8f0', fontSize: 12 },
        formatter: (params) => {
          const p = params.find((x) => x.seriesType === 'line')
          if (!p) return ''
          const row = rows[p.dataIndex]
          const risk = RISK_LABEL[row?.risk_level] ?? '—'
          let extra = ''
          if (hasBaseline && row) {
            const dev = ((row.bad_total_s - mean) / mean) * 100
            const sign = dev >= 0 ? '+' : ''
            extra = `<br/>较基线 ${sign}${dev.toFixed(1)}%`
          }
          return `${p.axisValue}<br/>低头 ${formatDuration(row?.bad_total_s ?? 0)}<br/>风险 ${risk}${extra}`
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
          color: '#94a3b8',
          margin: 8
        },
        axisLine: { lineStyle: { color: '#334155' } }
      },
      yAxis: {
        type: 'value',
        name: '分钟',
        nameGap: 10,
        nameTextStyle: { fontSize: 10, color: '#64748b', align: 'right' },
        axisLabel: { fontSize: 10, color: '#94a3b8' },
        splitLine: { lineStyle: { color: '#1e293b' } },
        // 让基线不贴边，留出上下呼吸空间
        scale: true
      },
      series: [
        {
          type: 'line',
          data: minutes,
          smooth: 0.3,
          symbol: 'circle',
          symbolSize: 5,
          showSymbol: dates.length <= 14,
          lineStyle: { width: 2, color: '#38bdf8' },
          itemStyle: { color: '#38bdf8', borderColor: '#0b1120', borderWidth: 1 },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(56, 189, 248, 0.28)' },
                { offset: 1, color: 'rgba(56, 189, 248, 0)' }
              ]
            }
          },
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
