import { defineConfig } from 'vite';
import tailwindcss from '@tailwindcss/vite';

// El build se sirve desde Django en /static/ (ver STATICFILES_DIRS en
// geoagents/settings.py). Los nombres de fichero son fijos para que el
// directorio dist/ versionado no cambie de nombres en cada build.
export default defineConfig(({ command }) => ({
  plugins: [tailwindcss()],
  base: command === 'build' ? '/static/' : '/',
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
    rollupOptions: {
      output: {
        entryFileNames: 'viewer/viewer.js',
        chunkFileNames: 'viewer/[name].js',
        assetFileNames: 'viewer/[name][extname]',
      },
    },
  },
  server: {
    // `npm run dev` con `python manage.py runserver` en el puerto 8000.
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
}));
