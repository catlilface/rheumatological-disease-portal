import { LiquidGlass } from 'simple-liquid-glass'

export default function NavigationGlass({ dark }: { dark: boolean }) {
  return (
    <div className="header__glass" aria-hidden="true">
      <LiquidGlass
        radius={15}
        lensProfile="material"
        lensOptions={{ strength: 0.075 }}
        blur={12}
        frost={0.1}
        borderColor="rgba(160, 197, 207, 0)"
        glassColor={
          dark ? 'rgba(25, 64, 77, 0.12)' : 'rgba(155, 205, 220, 0.09)'
        }
      />
    </div>
  )
}
