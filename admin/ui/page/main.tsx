// The panel as a page of the website itself, at /admin: nothing of take.one around it. The server
// (takeone_admin/views.py) answers with it only to somebody who is signed in and comes in a tab.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { Panel } from '../src/index.ts'
import { BASE, hostOf, told } from './host.ts'
import './page.css'

const host = hostOf(told())
const router = createBrowserRouter([{ path: `${BASE}/*`, element: <Panel host={host} /> }])

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
)
