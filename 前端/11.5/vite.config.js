import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { installAnalysis } from './manual-analysis.js'

const cloudPreview = process.env.VITE_API_BASE === '/cloud'
const cloudReadRoutes = /^\/cloud\/api\/v1\/(?:report\/(?:daily|trend)|group\/overview|device\/neck-001\/status)(?:\?|$)/
/**
 * Vite 构建配置
 *
 * 性能相关的两个决定：
 *
 * 1) manualChunks 把 ECharts / Vue 拆成独立 chunk
 *    - 首屏能并行下载（HTTP/2 下多路复用），不再挤在一个 560KB 的大包里
 *    - ECharts 版本不变时可长期命中浏览器缓存，改业务代码不用重下
 *
 * 2) build.target = es2019
 *    手机浏览器（含 iOS 14 / 安卓 8 起的 WebView）对 es2020 的 ?. 和 ?? 支持不齐，
 *    降一档换取更广的兼容性，代价只有几 KB。
 */
export default defineConfig({
  plugins: [vue(), { name: 'manual-analysis', configureServer: installAnalysis }],

  server: {
    // 绑定所有网卡，方便手机在同一局域网直接访问调试
    host: cloudPreview ? '127.0.0.1' : true,
    port: cloudPreview ? 5174 : 5173,
    proxy: cloudPreview ? {
      '/cloud/': {
        target: 'http://127.0.0.1:8802',
        rewrite: path => path.slice('/cloud'.length),
        bypass: req => req.method !== 'GET' || !cloudReadRoutes.test(req.url) ? false : undefined
      }
    } : undefined
  },

  build: {
    target: 'es2019',
    cssCodeSplit: true,
    // ECharts 本体就接近 500KB（min），单独成 chunk 后触发默认阈值告警属正常现象
    chunkSizeWarningLimit: 700,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            if (id.includes('echarts') || id.includes('zrender')) return 'echarts'
            if (id.includes('/vue/') || id.includes('@vue/')) return 'vue'
            return 'vendor'
          }
        }
      }
    }
  }
})
