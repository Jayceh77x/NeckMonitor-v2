import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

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
  plugins: [vue()],

  server: {
    // 绑定所有网卡，方便手机在同一局域网直接访问调试
    host: true,
    port: 5173
    // 接真接口时可加代理，避开浏览器跨域：
    // proxy: {
    //   '/api': { target: 'http://<EIP>:8080', changeOrigin: true }
    // }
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
