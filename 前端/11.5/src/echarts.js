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
  // 基线参考线与异常点均须显式注册，缺失时 ECharts 会静默不绘制
  MarkLineComponent,
  MarkPointComponent
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

// 不注册 AxisPointerComponent：TooltipComponent 的 install 内部已经装了 axisPointer，
// 重复注册是幂等的，但省掉这行能少带一点模块。
echarts.use([
  BarChart, LineChart, GridComponent, TooltipComponent,
  MarkLineComponent, MarkPointComponent, CanvasRenderer
])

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
 * 原来这里还有一个 verticalGradient() 辅助函数，给柱状图和折线面积图做渐变填充。
 * 渐变不承载任何信息，只是让画面「看起来丰富」，属于装饰性视觉；
 * 两个图表都改成纯色之后，这个函数已无调用方，一并删除，避免留死代码。
 */

export default echarts
