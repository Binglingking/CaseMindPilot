import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 部署时，资源与 API 共用同一个应用前缀。
// - 生产：`vite build` 会给所有静态资源加 /v2/tc-lapp-casemind/ 前缀
// - 开发：dev server 也用相同 base，同时把 /v2/tc-lapp-casemind/api/* 代理到后端 8900
const APP_PREFIX = '/v2/tc-lapp-casemind';

export default defineConfig({
  base: `${APP_PREFIX}/`,
  plugins: [react()],
  server: {
    host: '0.0.0.0',   // 监听所有网络接口，局域网内可访问
    port: 5174,
    strictPort: true,    // 端口被占用直接报错，不要静默漂到 5174
    proxy: {
      // 生产 nginx 会剥掉 /v2/tc-lapp-casemind 前缀再转给后端；
      // 这里 dev 侧同时保留 /api 和 /v2/tc-lapp-casemind/api 两条代理，两种前端写法都能跑
      [`${APP_PREFIX}/api`]: {
        target: 'http://127.0.0.1:8900',
        changeOrigin: true,
        rewrite: (path) => path.replace(APP_PREFIX, ''),
      },
      '/api': {
        target: 'http://127.0.0.1:8900',
        changeOrigin: true,
      },
      // 执行产物（截图/视频/trace）：报告与调试页会引用带前缀的 /artifacts/...，
      // dev 下必须代理到后端静态挂载，否则被 SPA fallback 吃掉返回 index.html。
      [`${APP_PREFIX}/artifacts`]: {
        target: 'http://127.0.0.1:8900',
        changeOrigin: true,
        rewrite: (path) => path.replace(APP_PREFIX, ''),
      },
    },
  },
});
