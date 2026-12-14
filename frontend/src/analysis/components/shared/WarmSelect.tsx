/**
 * WarmSelect — 基于 Radix Select 的统一暖纸风下拉选择器。
 * 替代世界观内散落的原生 <select>，适配原稿纸 / 羊皮纸 / 夜读黑三种皮肤，
 * 并阻止展开状态下按 Esc 误关外层弹窗。
 */
import { Select as SelectPrimitive } from "radix-ui"
import { Check, ChevronDown } from "lucide-react"
import { cn } from "../../lib/utils"

export interface WarmSelectOption {
  value: string
  label: string
}

export interface WarmSelectProps {
  value: string
  onValueChange: (value: string) => void
  options: WarmSelectOption[]
  ariaLabel?: string
  placeholder?: string
  className?: string
  disabled?: boolean
}

export function WarmSelect({
  value,
  onValueChange,
  options,
  ariaLabel,
  placeholder = "请选择…",
  className,
  disabled = false,
}: WarmSelectProps) {
  return (
    <SelectPrimitive.Root value={value} onValueChange={onValueChange} disabled={disabled}>
      <SelectPrimitive.Trigger
        aria-label={ariaLabel}
        className={cn(
          "inline-flex h-8 min-w-0 items-center justify-between gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-xs text-[var(--c-text)] outline-none transition hover:border-[var(--c-border-strong)] focus-visible:border-[var(--c-brand)] focus-visible:ring-2 focus-visible:ring-[var(--c-brand)]/20 disabled:cursor-not-allowed disabled:opacity-50",
          className,
        )}
      >
        <SelectPrimitive.Value placeholder={placeholder} />
        <SelectPrimitive.Icon className="shrink-0 text-[var(--c-text-mute)]">
          <ChevronDown size={13} />
        </SelectPrimitive.Icon>
      </SelectPrimitive.Trigger>
      <SelectPrimitive.Portal>
        <SelectPrimitive.Content
          position="popper"
          sideOffset={4}
          onEscapeKeyDown={(event) => {
            event.stopPropagation()
          }}
          className="z-[140] max-h-64 min-w-[var(--radix-select-trigger-width)] overflow-hidden rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-1 text-[var(--c-text)] shadow-xl"
        >
          <SelectPrimitive.Viewport className="p-0.5">
            {options.map((opt) => (
              <SelectPrimitive.Item
                key={opt.value}
                value={opt.value}
                className="relative flex cursor-pointer select-none items-center justify-between gap-3 rounded-md py-1.5 pl-2.5 pr-7 text-xs text-[var(--c-text)] outline-none transition data-[highlighted]:bg-[var(--c-brand-faint)] data-[highlighted]:text-[var(--c-brand-hover)] data-[state=checked]:font-semibold"
              >
                <SelectPrimitive.ItemText>{opt.label}</SelectPrimitive.ItemText>
                <SelectPrimitive.ItemIndicator className="absolute right-2 inline-flex items-center text-[var(--c-brand)]">
                  <Check size={12} />
                </SelectPrimitive.ItemIndicator>
              </SelectPrimitive.Item>
            ))}
          </SelectPrimitive.Viewport>
        </SelectPrimitive.Content>
      </SelectPrimitive.Portal>
    </SelectPrimitive.Root>
  )
}
