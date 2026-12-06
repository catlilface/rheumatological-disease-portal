import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { fileURLToPath } from 'node:url'
import type { ClientRequest, IncomingMessage } from 'node:http'
import { validateAdminPath } from './src/shared/adminPath.ts'
import { defineConfig } from 'vitest/config'
import { t } from './src/shared/i18n/index.ts'

/** Onest Latin and Cyrillic subsets, preloaded with the page. */
const preloadFonts = /onest-(latin|cyrillic)-wght-normal-[\w-]+\.woff2$/

const bff = new URL(process.env.BFF_PROXY_TARGET ?? 'https://mis.clfs.wtf')

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    {
      name: 'portal-metadata',
      transformIndexHtml(_html, ctx) {
        return [
          {
            tag: 'meta',
            attrs: {
              name: 'portal-admin-path',
              content: validateAdminPath(
                loadEnv(
                  mode,
                  fileURLToPath(new URL('../', import.meta.url)),
                  'PORTAL_ADMIN_PATH',
                ).PORTAL_ADMIN_PATH ?? '/admin',
              ),
            },
            injectTo: 'head',
          },
          { tag: 'title', children: t('portal.title'), injectTo: 'head' },
          // Start loading the text face with the page, so it is usually
          // ready before the first render and the swap does not reflow text.
          ...Object.keys(ctx.bundle ?? {})
            .filter((file) => preloadFonts.test(file))
            .map((file) => ({
              tag: 'link',
              attrs: {
                rel: 'preload',
                as: 'font',
                type: 'font/woff2',
                href: '/' + file,
                crossorigin: '',
              },
              injectTo: 'head' as const,
            })),
          {
            tag: 'meta',
            attrs: { name: 'description', content: t('portal.description') },
            injectTo: 'head',
          },
        ]
      },
    },
  ],
  resolve: { tsconfigPaths: true },
  server: {
    proxy: {
      '/api/': {
        target: bff.origin,
        changeOrigin: true,
        ws: true,
        configure(proxy) {
          const forwardOrigin = (
            upstream: ClientRequest,
            request: IncomingMessage,
          ) => {
            // The upstream sees its own origin only for same-origin browser requests.
            const https =
              'encrypted' in request.socket && request.socket.encrypted
            const origin = `${https ? 'https' : 'http'}://${request.headers.host}`
            if (request.headers.origin === origin) {
              upstream.setHeader('Origin', bff.origin)
            } else {
              upstream.removeHeader('Origin')
            }
          }
          proxy.on('proxyReq', forwardOrigin)
          proxy.on('proxyReqWs', forwardOrigin)
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/app/testing/setup.ts'],
  },
}))
