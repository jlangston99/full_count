/*
 * FILE GUIDE — main.jsx
 * What this is: The browser entry point that boots the React app into the page.
 * What the user sees: Nothing directly — this mounts the full app shell (sidebar, routes, pages).
 * API endpoints: None here; all data fetching happens inside App and individual pages.
 */
// --- Section: Imports ---
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App.jsx'
import { syncDevToolsFromQuery } from './lib/devTools.js'

syncDevToolsFromQuery()

// --- Section: Mount the application ---
/**
 * Attach the React tree to the #root element in index.html.
 * StrictMode runs extra checks in development; BrowserRouter enables URL-based navigation.
 */
createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
)
