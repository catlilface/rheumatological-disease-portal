import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import '@app/styles/fonts.css'
import '@app/styles/global.css'
import { App } from '@app'
import { PublicSite } from './app/PublicSite'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <PublicSite>
        <App />
      </PublicSite>
    </BrowserRouter>
  </StrictMode>,
)
