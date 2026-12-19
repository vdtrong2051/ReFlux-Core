import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  esbuild: {
    jsx: 'automatic',
  },
  resolve: {
    alias: {
      react: path.resolve(here, 'node_modules/react'),
      'react/jsx-runtime': path.resolve(here, 'node_modules/react/jsx-runtime.js'),
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8767', ws: true, changeOrigin: false },
      '/health': 'http://127.0.0.1:8767',
      '/ready': 'http://127.0.0.1:8767',
    },
  },
  preview: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
});
