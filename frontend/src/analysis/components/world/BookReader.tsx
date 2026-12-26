import "./world-book.css"
import { useEffect, useRef, useState } from "react"
import { BookOpen, PenLine } from "lucide-react"
import { fetchChapterContent } from "../../api/client"
import AppModal from "../../../components/shared/AppModal"
import { goWriteChapter } from "../../lib/mainBridge"
import type { BookIndex } from "../../lib/worldIndex"

export function BookNotice({ book, retry }: { book: BookIndex; retry: () => void }) {
  if (!book.errors.length) return null
  return (
    <div className="book-notice" role="alert">
      {book.errors.join("、")}暂未载入，以下仅显示已读取的记录。
      <button className="btn" onClick={retry}>
        重试
      </button>
    </div>
  )
}

export function useChapterText(id: string, n: number) {
  const [data, setData] = useState<{ key: string; text: string; error?: boolean }>()
  const key = id + ":" + n
  useEffect(() => {
    if (!n) return
    let active = true
    fetchChapterContent(id, n)
      .then((c) => {
        if (active) setData({ key, text: c.content || "" })
      })
      .catch(() => {
        if (active) setData({ key, text: "", error: true })
      })
    return () => {
      active = false
    }
  }, [id, n, key])
  return data?.key === key ? data : undefined
}
export function Quote({ text, phrase }: { text: string; phrase?: string }) {
  const i = phrase ? text.indexOf(phrase) : -1
  const mark = useRef<HTMLElement>(null)
  useEffect(() => {
    mark.current?.scrollIntoView?.({ block: "center" })
  }, [i, text, phrase])
  return i < 0 || !phrase ? (
    <>{text}</>
  ) : (
    <>
      {text.slice(0, i)}
      <mark ref={mark}>{phrase}</mark>
      {text.slice(i + phrase.length)}
    </>
  )
}
export function BookReader({
  id,
  n,
  phrase,
  onClose,
}: {
  id: string
  n: number
  phrase?: string
  onClose: () => void
}) {
  const result = useChapterText(id, n)
  return (
    <AppModal
      title={"第 " + n + " 章 · 原文"}
      size="3xl"
      className="world-reader"
      onClose={onClose}
      actions={
        <button className="popup-secondary" onClick={() => goWriteChapter(id, n)}>
          <PenLine size={15} />
          回到稿纸
        </button>
      }
    >
      {result?.error ? (
        <p role="alert" className="p-6">
          原文暂时无法读取。
        </p>
      ) : !result ? (
        <p className="p-6">正在读取正文…</p>
      ) : (
        <>
          {phrase && !result.text.includes(phrase) && (
            <p className="book-notice">当前正文中没有找到这段原句，请核对章节版本。</p>
          )}
          <div className="world-prose">
            <Quote text={result.text || "本章暂无正文。"} phrase={phrase} />
          </div>
        </>
      )}
    </AppModal>
  )
}
export function ReadButton({ id, n, phrase }: { id: string; n: number; phrase?: string }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="btn" onClick={() => setOpen(true)}>
        <BookOpen />
        {phrase ? "定位原文" : "查看原文"}
      </button>
      {open && <BookReader id={id} n={n} phrase={phrase} onClose={() => setOpen(false)} />}
    </>
  )
}
