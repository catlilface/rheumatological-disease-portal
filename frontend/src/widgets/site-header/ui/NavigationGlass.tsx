import { LiquidGlass } from 'simple-liquid-glass'

export default function NavigationGlass() {
  return (
    <div className="header__nav-glass" aria-hidden="true">
      <LiquidGlass
        radius={22}
        lensProfile="material"
        lensOptions={{ strength: 0.12 }}
        blur={9}
        frost={0.08}
        borderColor="rgba(160, 197, 207, 0)"
        glassColor="rgba(155, 205, 220, 0.07)"
      />
    </div>
  )
}
