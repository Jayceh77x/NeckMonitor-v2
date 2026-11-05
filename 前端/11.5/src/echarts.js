/**
 * ECharts 统一注册入口
 *
 * 为什么单独抽一个文件：
 * 1) 原代码在两个图表组件里各写一遍 echarts.use(...)，注册项容易漂移——
 *    实际就漏了 MarkLineComponent，导致趋势图的基线参考线静默不渲染。
 * 2) 集中注册后，组件只 import 这个模块，打包时 ECharts 只被解析一次。
 *
 * 按需引入原则：只注册真正用到的图表与组件，不 import 整个 'echarts'。
 */
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  // ↓ 基线参考线（markLine）依赖这个组件，缺了它 setOption 不报错但画不出来
  MarkLineComponent
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

// 不注册 AxisPointerComponent：TooltipComponent 的 install 内部已经装了 axisPointer，
// 重复注册是幂等的，但省掉这行能少带一点模块。
echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

/**
 * 统一的 init 封装
 * - useDirtyRect: 只重绘变化区域，移动端滚动/缩放时更省电
 * - 容器尺寸为 0 时（如 v-show 隐藏状态）跳过初始化，避免 ECharts 报 width/height 警告并画出 0 尺寸图
 */
export function initChart(el) {
  if (!el) return null
  const { clientWidth, clientHeight } = el
  if (clientWidth === 0 || clientHeight === 0) return null
  return echarts.init(el, null, { renderer: 'canvas', useDirtyRect: true })
}

/**
 * 竖向线性渐变（纯对象写法）
 *
 * 不用 `new echarts.graphic.LinearGradient(...)` 是因为那会把 echarts 的
 * graphic 导出整块带进包里；ECharts 原生支持这种 {type:'linear', colorStops} 对象，
 * 效果完全一致，但少一个模块依赖。
 */
export function verticalGradient(from, to) {
  return {
    type: 'linear',
    x: 0,
    y: 0,
    x2: 0,
    y2: 1,
    colorStops: [
      { offset: 0, color: from },
      { offset: 1, color: to }
    ]
  }
}

export default echarts
