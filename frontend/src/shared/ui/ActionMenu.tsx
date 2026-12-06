import { useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import {
  Button,
  Dialog as AriaDialog,
  DialogTrigger,
  Popover,
} from 'react-aria-components'
import { usePortalScope } from './portalScope'
import './overlays.css'

export function ActionMenu({
  label,
  items,
  triggerText,
}: {
  label: string
  triggerText?: string
  items: {
    label: string
    select: () => void
    danger?: boolean
    opensDialog?: boolean
  }[]
}) {
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const { anchor, container } = usePortalScope()

  function toggle(next: boolean) {
    if (next) return setOpen(true)
    // Close first, then return focus to the trigger even when it was pressed
    // without receiving focus.
    flushSync(() => setOpen(false))
    trigger.current?.focus()
  }

  return (
    <div className="work-action-menu">
      {anchor}
      <DialogTrigger isOpen={open} onOpenChange={toggle}>
        <Button
          ref={trigger}
          className={
            triggerText
              ? 'work-quiet-button work-account-trigger'
              : 'work-quiet-button work-action-menu__trigger'
          }
          aria-label={label}
          isDisabled={items.length === 0}
        >
          <span aria-hidden="true">{triggerText ?? '…'}</span>
        </Button>
        <Popover
          className="work-action-menu__panel"
          placement="bottom end"
          offset={6}
          UNSTABLE_portalContainer={container}
        >
          <AriaDialog className="work-action-menu__list" aria-label={label}>
            {items.map((item, index) => (
              <button
                key={item.label}
                className="work-quiet-button work-action-menu__item"
                data-danger={item.danger || undefined}
                type="button"
                autoFocus={index === 0}
                aria-haspopup={
                  item.opensDialog === false ? undefined : 'dialog'
                }
                onClick={() => {
                  toggle(false)
                  item.select()
                }}
              >
                {item.label}
              </button>
            ))}
          </AriaDialog>
        </Popover>
      </DialogTrigger>
    </div>
  )
}
