import react from '@vitejs/plugin-react'
import { defineConfig, type ProxyOptions } from 'vite'

// Fixed local Spark UI targets. Preserve Spark's frame security headers:
// the iframe is now served under the same origin as SchemaCanvas.
// X-Forwarded-Context lets Spark prefix native links with the public mount.
function sparkUiProxy(prefix: string, port: number): ProxyOptions {
  const target = 'http://127.0.0.1:' + port
  return {
    target,
    changeOrigin: true,
    headers: { 'X-Forwarded-Context': prefix },
    rewrite: path => {
      const stripped = path.slice(prefix.length)
      return stripped.startsWith('/') ? stripped : '/' + stripped
    },
    configure(proxy) {
      proxy.on('proxyRes', (response, request) => {
        const location = response.headers.location
        if (typeof location !== 'string') return

        // Spark can issue root-relative or absolute redirects (e.g. /jobs/).
        // Keep redirects to the proxied Spark server within its mount, without
        // touching third-party/external links or duplicating an existing prefix.
        const pathWithPrefix = (path: string) =>
          path === prefix || path.startsWith(prefix + '/') || path.startsWith(prefix + '?')
            ? path
            : prefix + path
        if (location.startsWith('/') && !location.startsWith('//')) {
          response.headers.location = pathWithPrefix(location)
          return
        }
        try {
          const url = new URL(location)
          // Some Spark redirects use the incoming host rather than upstream.
          const host = request.headers.host
          if (url.origin === target || (host && url.host === host)) {
            response.headers.location = pathWithPrefix(url.pathname + url.search + url.hash)
          }
        } catch {
          // Relative redirects resolve naturally against the iframe URL.
        }
      })
    },
  }
}

const proxy = {
  '/api': {
    target: 'http://127.0.0.1:8000',
    changeOrigin: true,
  },
  // Regex boundaries prevent these routes capturing unrelated prefixes.
  '^/spark-live(?:/|$)': sparkUiProxy('/spark-live', 4040),
  '^/spark-archive(?:/|$)': sparkUiProxy('/spark-archive', 18080),
}

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy },
  preview: { proxy },
})
