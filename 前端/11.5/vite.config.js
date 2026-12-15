import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { installAnalysis } from './manual-analysis.js'

const cloudPreview = process.env.VITE_API_BASE === '/cloud'
const deployedDashboard = process.env.VITE_API_BASE === '/review/dashboard'
const legacyCloudAnalysis = cloudPreview && process.env.VITE_LEGACY_CLOUD_AI === '1'
const localAiPreview = process.env.VITE_API_BASE === '/local-data' && process.env.VITE_LOCAL_AI === '1'
const cloudReadRoutes = /^\/cloud\/api\/v1\/(?:report\/(?:daily|trend)|group\/overview|device\/neck-001\/status)(?:\?|$)/
const device = encodeURIComponent(process.env.VITE_DEVICE_ID?.trim() || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const extensionRoot = '/local-data/api/local/ai/'
const localReadRoutes = new RegExp(
  `^/local-data/api/v1/(?:report/(?:daily|trend)|group/overview|device/${device}/status)(?:\\?|$)`
  + `|^${extensionRoot}${device}/(?:reports|baseline)(?:\\?|$)`
)
const analyzeRoute = `${extensionRoot}${encodeURIComponent(process.env.VITE_DEVICE_ID?.trim() || '')}/analyze`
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
  base: deployedDashboard ? '/review/dashboard/' : '/',
  plugins: [
    vue(),
    {
      name: 'manual-analysis',
      configureServer(server) {
        if (legacyCloudAnalysis) {
          installAnalysis(server)
          return
        }
        server.middlewares.use('/manual-analysis', (_req, res) => {
          res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' })
          res.end('旧版云端日报分析未启用。')
        })
      }
    }
  ],

  server: {
    // 绑定所有网卡，方便手机在同一局域网直接访问调试
    host: cloudPreview || localAiPreview ? '127.0.0.1' : true,
    port: localAiPreview ? 5175 : cloudPreview ? 5174 : 5173,
    proxy: cloudPreview ? {
      '/cloud/': {
        target: 'http://127.0.0.1:8802',
        rewrite: path => path.slice('/cloud'.length),
        bypass: req => req.method !== 'GET' || !cloudReadRoutes.test(req.url) ? false : undefined
      }
    } : localAiPreview ? {
      '/local-data/': {
        target: 'http://127.0.0.1:8803',
        changeOrigin: true,
        rewrite: path => path.slice('/local-data'.length),
        bypass: req => {
          if (req.method === 'GET' && localReadRoutes.test(req.url)) return
          if (req.method === 'POST' && req.url === analyzeRoute && req.headers['x-local-ai'] === '1'
              && req.headers.origin === `http://${req.headers.host}`) return
          return false
        }
      }
    } : undefined
  },

  build: {
    copyPublicDir: !deployedDashboard,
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
