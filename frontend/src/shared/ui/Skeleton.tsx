import './skeleton.css'

export function Skeleton({ className }: { className?: string }) {
  return (
    <span
      className={className ? `skeleton ${className}` : 'skeleton'}
      aria-hidden="true"
    />
  )
}
