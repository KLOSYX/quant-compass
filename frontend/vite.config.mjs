import { defineConfig, transformWithOxc } from 'vite';
import react from '@vitejs/plugin-react';

const proxy = { '/api': 'http://127.0.0.1:8666' };

export default defineConfig(({ command }) => ({
    plugins: [
        // Existing React components and tests use .js, including files with JSX.
        {
            name: 'workbench-jsx',
            enforce: 'pre',
            transform(code, id) {
                if (!/\/src\/.*\.js$/.test(id) || id.includes('/node_modules/')) return;
                return transformWithOxc(code, id, {
                    lang: 'jsx',
                    jsx: { runtime: 'automatic', development: command === 'serve' }
                });
            }
        },
        react()
    ],
    optimizeDeps: { rolldownOptions: { moduleTypes: { '.js': 'jsx' } } },
    server: { host: '127.0.0.1', port: 3000, strictPort: true, proxy },
    preview: { host: '127.0.0.1', port: 3000, strictPort: true, proxy },
    build: { outDir: 'build', assetsDir: 'static' },
    test: {
        environment: 'jsdom',
        globals: true,
        setupFiles: ['./src/setupTests.js'],
        unstubGlobals: true,
        maxWorkers: 4
    }
}));
