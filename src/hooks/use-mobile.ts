import * as React from "react"

const MOBILE_BREAKPOINT = 768

export function useIsMobile() {
  // Must start `false` on both server and client's first render (SSR has
  // no window to check) — only measure the real value once mounted, or
  // this becomes a hydration mismatch on narrow viewports.
  const [isMobile, setIsMobile] = React.useState(false)

  React.useEffect(() => {
    const mql = window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`)
    const onChange = () => {
      setIsMobile(window.innerWidth < MOBILE_BREAKPOINT)
    }
    mql.addEventListener("change", onChange)
    onChange()
    return () => mql.removeEventListener("change", onChange)
  }, [])

  return isMobile
}
