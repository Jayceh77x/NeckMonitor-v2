<script setup>
import { ref, onMounted, onBeforeUnmount, computed, watch, nextTick } from 'vue'
import { initChart } from '../echarts'
import { formatDuration, isComparableSample } from '../utils/format'

const props = defineProps({
  series: { type: Array, required: true },
  points: { type: Array, required: true },
  baseline: { type: Object, required: true },
  anomalyDates: { type: Array, default: () => [] }
})

const selectedDate = ref('')
const dates = computed(() => [...new Set([
  ...props.series.map(row => row.date),
  ...props.points.map(row => row.date)
])].sort())
const pointsByDate = computed(() => new Map(props.points.map(row => [row.date, row])))
const activeIndex = computed(() => {
  const selected = dates.value.indexOf(selectedDate.value)
  return selected >= 0 ? selected : dates.value.length - 1
})
const activeDate = computed(() => dates.value[activeIndex.value])
watch(dates, available => {
  if (!available.includes(selectedDate.value)) selectedDate.value = available[available.length - 1] || ''
}, { immediate: true })
const activePoint = computed(() => pointsByDate.value.get(activeDate.value))
const activeIncomparable = computed(() => !!activePoint.value && !isComparableSample(activePoint.value))
const activeRatio = computed(() => {
  if (activeIncomparable.value) return '数据不可比'
  return activePoint.value?.total_s > 0 && Number.isFinite(activePoint.value.bad_ratio)
    ? `${Math.round(activePoint.value.bad_ratio * 1000) / 10}%` : '—'
})

function selectIndex(index) {
  const date = dates.value[index]
  if (date) selectedDate.value = date
}

function selectFromChart(event) {
  const pixel = [event.offsetX, event.offsetY]
  if (!chart.containPixel({ gridIndex: 0 }, pixel)) return
  selectIndex(chart.convertFromPixel({ xAxisIndex: 0 }, pixel[0]))
}

/**
 * canvas 不认 CSS 变量，颜色写实值；与 src/style.css 的令牌一一对应。
 */
const C = {
  line: '#b67522',
  point: '#fff',
  signal: '#62617d',
  axis: '#656881',
  split: '#dfdfe9'
}
const MONO = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace"

const chartEl = ref(null)
let chart = null
let ro = null

function pickInterval(count, width) {
  const maxLabels = Math.max(3, Math.floor(width / 52))
  return Math.max(0, Math.ceil(count / maxLabels) - 1)
}

function isUsableSeriesRow(row) {
  return !!row && Number.isFinite(row.bad_total_s) && row.bad_total_s >= 0 && row.risk_level != null
}

function renderChart() {
  const el = chartEl.value
  if (!el || el.clientWidth === 0 || el.clientHeight === 0) return
  if (!chart) {
    chart = initChart(el)
    chart?.getZr().on('click', selectFromChart)
  }
  if (!chart) return

  const seriesByDate = new Map(props.series.map(row => [row.date, row]))
  const seconds = dates.value.map(date => {
    const point = pointsByDate.value.get(date)
    if (point) return point.total_s > 0 || point.bad_s > 0 ? point.bad_s : null
    const row = seriesByDate.get(date)
    return isUsableSeriesRow(row) ? row.bad_total_s : null
  })
  const mean = props.baseline?.bad_total_s_mean
  const markers = [{ xAxis: activeDate.value, label: { show: false } }]
  if (Number.isFinite(mean) && mean > 0) {
    markers.push({
      yAxis: mean,
      lineStyle: { type: 'dashed', color: C.signal, width: 1 },
      label: {
        formatter: `基线 ${formatDuration(mean)}`,
        color: C.signal,
        fontSize: 10,
        position: 'insideStartTop'
      }
    })
  }

  chart.setOption(
    {
      animation: false,
      tooltip: {
        trigger: 'axis',
        confine: true,
        renderMode: 'richText',
        formatter: params => {
          const index = params[0]?.dataIndex
          const date = dates.value[index]
          const duration = seconds[index]
          if (!date || !Number.isFinite(duration)) return '暂无有效读数'
          // 没有 point 的 series-only 是独立兼容结构，不调用实际样本校验。
          const hasPoint = pointsByDate.value.has(date)
          const comparable = hasPoint
            ? isComparableSample(pointsByDate.value.get(date))
            : isUsableSeriesRow(seriesByDate.get(date))
          const risk = comparable
            ? ['良好', '关注', '预警', '高风险'][seriesByDate.get(date)?.risk_level] : null
          const delta = comparable && mean > 0 ? (duration - mean) / mean * 100 : null
          return [date, `低头 ${duration} 秒`, risk && `姿态风险 · ${risk}`,
            !comparable && '数据不可比 · 仅展示原始不良增量',
            delta !== null && `较基线 ${delta > 0 ? '+' : ''}${delta.toFixed(1)}%`,
            props.anomalyDates.includes(date) && '有异常复核'].filter(Boolean).join('\n')
        }
      },
      grid: { left: 2, right: 12, top: 20, bottom: 2, containLabel: true },
      xAxis: {
        type: 'category',
        data: dates.value,
        axisTick: { show: false },
        axisLabel: {
          interval: pickInterval(dates.value.length, chart.getWidth() || 320),
          formatter: date => date.slice(5),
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
          data: seconds,
          symbol: 'circle',
          symbolSize: (_, { dataIndex }) => dataIndex === activeIndex.value ? 11 : 5,
          showSymbol: true,
          lineStyle: { width: 2.5, color: C.line },
          itemStyle: { color: C.line, borderColor: C.point, borderWidth: 1.5 },
          markPoint: {
            symbol: 'diamond',
            symbolSize: 13,
            symbolOffset: [0, -12],
            label: { show: false },
            itemStyle: { color: '#a8422d' },
            data: dates.value.flatMap((date, index) =>
              props.anomalyDates.includes(date) && Number.isFinite(seconds[index])
                ? [{ coord: [date, seconds[index]] }] : [])
          },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'solid', color: C.line, width: 1.5, opacity: 0.75 },
            data: markers
          }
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
      if (box && box.width > 0 && box.height > 0) handleResize()
    })
    ro.observe(chartEl.value)
  } else {
    window.addEventListener('resize', handleResize)
  }
})

function handleResize() {
  if (chart) chart.resize()
  scheduleRender()
}

watch(
  () => [props.series, props.points, props.baseline, props.anomalyDates, activeDate.value],
  () => scheduleRender()
)

onBeforeUnmount(() => {
  cancelAnimationFrame(rafId)
  ro && ro.disconnect()
  window.removeEventListener('resize', handleResize)
  chart?.getZr().off('click', selectFromChart)
  chart?.dispose()
  chart = null
})

defineExpose({ resize: handleResize })
</script>

<template>
  <div ref="chartEl" class="chart" role="img" aria-label="14 天低头时长趋势折线图，点击图中日期查看详情"></div>
  <section v-if="activeDate" class="day-detail" aria-label="单日趋势详情">
    <div class="day-heading">
      <time :datetime="activeDate" class="num">{{ activeDate }}</time>
      <div class="day-controls">
        <button type="button" :aria-disabled="activeIndex === 0" @click="selectIndex(activeIndex - 1)">前一天</button>
        <button type="button" :aria-disabled="activeIndex === dates.length - 1" @click="selectIndex(activeIndex + 1)">后一天</button>
      </div>
    </div>
    <div class="day-reading" aria-live="polite">
      <span class="sr-only">{{ activeDate }}</span>
      <p v-if="anomalyDates.includes(activeDate)">有异常复核，可在下方查看依据。</p>
      <p v-if="!activePoint">该日数据缺失</p>
      <template v-else>
          <p v-if="activeIncomparable">数据不可比 · 仅展示原始不良增量</p>
          <p v-else-if="activePoint.total_s === 0">该日无有效监测</p>
        <dl>
          <div><dt>监测时长</dt><dd>{{ activePoint.total_s }} 秒</dd></div>
          <div><dt>低头时长</dt><dd>{{ activePoint.bad_s }} 秒</dd></div>
          <div><dt>低头占比</dt><dd>{{ activeRatio }}</dd></div>
        </dl>
      </template>
    </div>
  </section>
</template>

<style scoped>
.chart {
  width: 100%;
  height: 240px;
  cursor: crosshair;
}
@media (min-width: 480px) {
  .chart {
    height: 260px;
  }
}
.day-detail {
  margin-top: 8px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-left: 3px solid #b67522;
  border-radius: 8px;
  background: var(--surface-2);
}
.day-heading,
.day-controls {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 6px 10px;
}
.day-heading time {
  font-size: 14px;
  font-weight: 600;
}
.day-controls button {
  padding: 4px 8px;
  min-height: 32px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
}
.day-controls [aria-disabled="true"] {
  color: var(--text-3);
  cursor: default;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  clip-path: inset(50%);
  overflow: hidden;
  white-space: nowrap;
}
.day-reading dl {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  margin: 8px 0 0;
}
.day-reading dt,
.day-reading p {
  color: var(--text-2);
  font-size: 12px;
}
.day-reading p {
  margin: 6px 0 0;
}
.day-reading dd {
  margin: 0;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
</style>
