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
});
