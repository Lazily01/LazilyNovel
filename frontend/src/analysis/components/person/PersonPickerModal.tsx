/**
 * 人物列表弹窗（居中）· 世界观入口页「人物档案」直开
 * 2026-09-10：入口页点击人物档案 → 先弹全部人物列表（搜索/角色筛选），
 * 点选后进入 EntityModal 人物档案；底部可进完整人物页。
 */
import { useMemo, useState } from "react"
import { Search, Users, X } from "lucide-react"
import type { PersonSummary } from "@/api/client"
import { cn } from "@/lib/utils"

interface Props {
  novelId: string
  persons: PersonSummary[]
  onPick: (name: string) => void
  onOpenPage: () => void
  onClose: () => void
}

const ROLE_LABEL: Record<string, { label: string; cls: string }> = {
  main: { label: "主角", cls: "bg-emerald-50 text-emerald-700" },
  major: { label: "重要配角", cls: "bg-amber-50 text-amber-800" },
  minor: { label: "配角", cls: "bg-stone-100 text-stone-500" },
}

const AVATAR_COLORS = [
  "linear-gradient(135deg,#1d4ed8,#3b82f6)",
  "linear-gradient(135deg,#b45309,#f59e0b)",
  "linear-gradient(135deg,#be185d,#ec4899)",
  "linear-gradient(135deg,#0f766e,#14b8a6)",
  "linear-gradient(135deg,#7c2d12,#c2410c)",
  "linear-gradient(135deg,#334155,#64748b)",
]
function pickColor(name: string): string {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 997
  return AVATAR_COLORS[h % AVATAR_COLORS.length]
}

export function PersonPickerModal({ persons, onPick, onOpenPage, onClose }: Props) {
  const [q, setQ] = useState("")
  const [role, setRole] = useState<"all" | "main" | "major">("all")

  const filtered = useMemo(() => {
    const kw = q.trim()
    return persons
      .filter((p) => (role === "all" ? true : p.role === role))
      .filter((p) => (!kw ? true : (p.name + (p.description ?? "")).includes(kw)))
  }, [persons, q, role])

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center p-4"
      style={{ background: "rgb(35 33 29 / 0.4)", backdropFilter: "blur(5px)" }}
      onClick={onClose}
    >
      <div
        className="pm-modal flex max-h-[88vh] w-full max-w-[760px] flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={`人物档案 · 共 ${persons.length} 位`}
      >
        {/* 头部 */}
        <div className="pm-head">
          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full font-display text-lg font-bold text-white" style={{ background: "linear-gradient(135deg,#0f766e,#14b8a6)" }}>
            <Users size={18} />
          </span>
          <div className="min-w-0 flex-1">
            <h2 className="pm-title">人物档案</h2>
            <span className="pm-sub">共 {persons.length} 位 · 点击查看档案 · 点「浏览全部」进完整页</span>
          </div>
          <button className="pm-x" onClick={onClose} aria-label="关闭">
            <X size={16} />
          </button>
        </div>

        {/* 搜索 + 筛选 */}
        <div className="flex items-center gap-2 border-b border-[var(--c-border)] px-5 py-3">
          <div className="flex min-w-0 flex-1 items-center gap-2 rounded-[10px] border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5">
            <Search size={14} className="shrink-0 text-[var(--c-text-mute)]" />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="搜索人物…"
              className="w-full bg-transparent text-[13px] outline-none placeholder:text-[var(--c-text-mute)]"
            />
          </div>
          <div className="flex shrink-0 gap-1">
            {([
              ["all", "全部"],
              ["main", "主角"],
              ["major", "重要配角"],
            ] as const).map(([k, label]) => (
              <button
                key={k}
                onClick={() => setRole(k)}
                className={cn(
                  "rounded-full border px-2.5 py-1 text-[11px] transition",
                  role === k
                    ? "border-[var(--c-brand)] bg-[var(--c-brand-faint)] text-[var(--c-brand-hover)]"
                    : "border-[var(--c-border)] text-[var(--c-text-mute)] hover:border-[var(--c-border-strong)]",
                )}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* 列表 */}
        <div className="pm-body min-h-0 flex-1 overflow-y-auto">
          {filtered.length === 0 && <p className="pm-empty">没有匹配的人物</p>}
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {filtered.map((p) => {
              const roleInfo = ROLE_LABEL[p.role] ?? ROLE_LABEL.minor
              return (
                <button
                  key={p.name}
                  className="group flex items-center gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2.5 text-left transition hover:border-[var(--c-brand)] hover:shadow-[0_8px_20px_-12px_rgba(24,39,32,0.3)]"
                  onClick={() => onPick(p.name)}
                >
                  <span
                    className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full font-display text-base font-bold text-white"
                    style={{ background: pickColor(p.name) }}
                  >
                    {p.name.slice(0, 1)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <b className="truncate font-display text-[14px] text-stone-900">{p.name}</b>
                      <span className={cn("shrink-0 px-1.5 py-0.5 text-[9.5px] font-medium", roleInfo.cls)}>{roleInfo.label}</span>
                    </span>
                    <span className="mt-0.5 block truncate text-[11px] text-stone-500">{p.description || "暂无人物简介"}</span>
                  </span>
                  <span className="shrink-0 text-right text-[10px] text-stone-400">
                    <b className="block font-display text-[13px] font-bold text-stone-800">{p.chapter_count}</b>
                    出场章
                  </span>
                </button>
              )
            })}
          </div>
        </div>

        {/* 底部：进完整页 */}
        <div className="border-t border-[var(--c-border)] px-5 py-3 text-right">
          <button className="text-[12px] font-medium text-emerald-700 hover:text-emerald-900" onClick={onOpenPage}>
            浏览全部 · 进入完整人物页 →
          </button>
        </div>
      </div>
    </div>
  )
}
