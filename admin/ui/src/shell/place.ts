// Where the panel is. The page around it may keep it while the address is somewhere else (its
// `keptUnder`): then it is closed, and stays at the place it was at.
import { createContext, useContext, useState } from 'react'
import { useLocation, type Location } from 'react-router'
import { inside } from '../route.ts'

export interface PanelPlace {
  location: Location
  isOpen: boolean
}

export function usePanelPlace(base: string): PanelPlace {
  const now = useLocation()
  const [last, setLast] = useState(now)
  const isOpen = inside(base, now.pathname)
  if (isOpen && last !== now) setLast(now)
  return { location: isOpen ? now : last, isOpen }
}

export const PlaceContext = createContext<PanelPlace | null>(null)

export function usePlace(): PanelPlace {
  const place = useContext(PlaceContext)
  if (!place) throw new Error('only inside <Panel>')
  return place
}
