import { readFile } from 'node:fs/promises'
import * as util from 'node:util'

// Local preview only. Keep credentials and the paid request outside the Vue bundle.
export function installAnalysis(server) {
  let busy = false
  let next = 0
  server.middlewares.use('/manual-analysis', async (req, res) => {
    const reply = (status, text) => {
      res.writeHead(status, { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' })
      res.end(text)
    }
    if (!['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)
      || !/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(req.headers.host)
      || req.headers.origin !== 'http://' + req.headers.host)
      return reply(403, '请在本机通过 localhost 或 127.0.0.1 使用分析。')
    if (req.method !== 'POST' || req.headers['content-type'] !== 'application/json'
      || !(Number(req.headers['content-length']) <= 128)) return reply(400, '请求无效')

    let total, down
    try {
      let body = ''
      for await (const chunk of req) body += chunk
      ;({ total, down } = JSON.parse(body))
    } catch { return reply(400, '请求无效') }
    if (![total, down].every(Number.isFinite) || total <= 0 || total > 86400 || down < 0 || down > total)
      return reply(400, '暂无有效日报数据。')
    if (busy || Date.now() < next) return reply(429, '请稍后再试，每 15 秒最多分析一次。')
    busy = true
    try {
      const key = process.env.DEEPSEEK_API_KEY || util.parseEnv(
        await readFile(new URL('../../云端/.env', import.meta.url), 'utf8')
      ).DEEPSEEK_API_KEY
      if (!key) return reply(503, '本机未配置 DeepSeek 密钥。')
      next = Date.now() + 15000
      const response = await fetch('https://api.deepseek.com/chat/completions', {
        method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15000),
        headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model: 'deepseek-flash', thinking: { type: 'disabled' }, max_tokens: 96,
          messages: [{ role: 'user', content:
            `监测${total}秒，低头${down}秒，占${+(down / total * 100).toFixed(1)}%。用中文简析占比并给一条可执行的姿势建议，共60字内。短样本勿推断全天，不诊断。` }]
        })
      })
      if (response.status === 402) return reply(503, 'DeepSeek 余额不足。')
      if (!response.ok) throw new Error()
      const choice = (await response.json()).choices[0]
      if (choice.finish_reason !== 'stop' || !choice.message.content?.trim()) throw new Error()
      reply(200, choice.message.content.trim())
    } catch (error) {
      reply(503, error.code === 'ENOENT' ? '未找到本机 DeepSeek 配置。' : 'DeepSeek 分析失败，请稍后重试。')
    } finally {
      busy = false
    }
  })
}
