import type { Theme } from "@fluentui/react-components"
import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from "react"
import { appDarkTheme, appTheme } from "./theme"

export type ThemeMode = "light" | "dark"

const STORAGE_KEY = "itsupport.theme"

export function themeFor(mode: ThemeMode): Theme {
  return mode === "dark" ? appDarkTheme : appTheme
}

function initialMode(): ThemeMode {
  try {
    const stored = globalThis.localStorage?.getItem(STORAGE_KEY)
    if (stored === "light" || stored === "dark") return stored
  } catch {
    // Storage may be blocked; fall through to the system preference.
  }
  const query = globalThis.matchMedia?.("(prefers-color-scheme: dark)")
  return query?.matches ? "dark" : "light"
}

type ThemeModeValue = { mode: ThemeMode; toggle: () => void }

const ThemeModeContext = createContext<ThemeModeValue>({ mode: "light", toggle: () => {} })

/** Follows the system preference until the person picks a mode. */
export function ThemeModeProvider({ children }: { children: (mode: ThemeMode) => ReactNode }) {
  const [mode, setMode] = useState<ThemeMode>(initialMode)
  const [chosen, setChosen] = useState(false)
  useEffect(() => {
    const query = globalThis.matchMedia?.("(prefers-color-scheme: dark)")
    if (!query || chosen) return
    const follow = (event: MediaQueryListEvent) => setMode(event.matches ? "dark" : "light")
    query.addEventListener?.("change", follow)
    return () => query.removeEventListener?.("change", follow)
  }, [chosen])
  useEffect(() => {
    document.documentElement.style.colorScheme = mode
  }, [mode])
  const toggle = useCallback(() => {
    setChosen(true)
    setMode((current) => {
      const next = current === "dark" ? "light" : "dark"
      try {
        globalThis.localStorage?.setItem(STORAGE_KEY, next)
      } catch {
        // Not persisted; the choice still holds for this page.
      }
      return next
    })
  }, [])
  return (
    <ThemeModeContext.Provider value={{ mode, toggle }}>{children(mode)}</ThemeModeContext.Provider>
  )
}

export function useThemeMode(): ThemeModeValue {
  return useContext(ThemeModeContext)
}
