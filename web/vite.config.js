import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// 前端构建产物位于 web/dist，与后端 Python 包完全分离。
// 开发服务器只代理 /api（以及历史上传/健康检查路径）到 Flask master。
// 注意: 构建会清空输出目录 —— 需要长期保留的静态资源放在 web/public/
// （构建时原样拷贝，如 notice.txt、explanation.png）。
export default defineConfig({
  plugins: [vue()],
  base: '/',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    // 本地开发时代理 API 到 master（默认 25565）
    proxy: {
      '/api': 'http://127.0.0.1:25565',
      // 历史实验图片 URL 固定为 /static/uploads/...，开发时需转发。
      '/static/uploads': 'http://127.0.0.1:25565',
      '/healthz': 'http://127.0.0.1:25565',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
  },
})
