import { useBackdropMotion } from './useBackdropMotion'
import './backdrop.css'

export function PageBackdrop() {
  const motion = useBackdropMotion()
  return (
    <div className="page-backdrop" data-motion={motion} aria-hidden="true">
      <span className="page-backdrop__field page-backdrop__field--lagoon" />
      <span className="page-backdrop__field page-backdrop__field--dusk" />
      <span className="page-backdrop__field page-backdrop__field--mint" />
      <span className="page-backdrop__field page-backdrop__field--glow" />
    </div>
  )
}
