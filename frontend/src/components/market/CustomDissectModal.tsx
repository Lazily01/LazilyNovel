/**
 * 指定书号 / 贴竞品正文直接拆解弹窗。
 *
 * 解决扫榜入口只能从当前 TOP N 选书的限制：作者可以直接输入七猫/番茄/起点书号或链接
 * 抓取前 3 章，或直接粘贴站外/本地竞品的书名、简介与开篇正文送入 AI 解剖台。
 */
import { useMemo, useState } from 'react';
import { BookOpen, FileText, Globe, Loader2, Sparkles, TriangleAlert } from 'lucide-react';
import AppModal from '../shared/AppModal';
import {
  fetchMarketBook,
  type BookChapterText,
  type BookDetail,
  type MarketPlatform,
} from '../../lib/api/market';

interface Props {
  initialPlatform: MarketPlatform;
  onClose: () => void;
  onBenchmark: (book: BookDetail) => void;
}

const PLATFORM_LABELS: { id: MarketPlatform; label: string }[] = [
  { id: 'qimao', label: '七猫' },
  { id: 'fanqie', label: '番茄' },
  { id: 'qidian', label: '起点' },
];

export function extractMarketBookTarget(
  raw: string,
  fallbackPlatform: MarketPlatform,
): { platform: MarketPlatform; bookId: string; detectedFromUrl: boolean } | null {
  const input = raw.trim();
  if (!input) return null;

  const qimaoMatch = input.match(/qimao\.com\/[^\d]*?(\d{4,20})/i);
  if (qimaoMatch) {
    return { platform: 'qimao', bookId: qimaoMatch[1], detectedFromUrl: true };
  }
  const fanqieMatch = input.match(/fanqienovel\.com\/page\/(\d{4,20})/i);
  if (fanqieMatch) {
    return { platform: 'fanqie', bookId: fanqieMatch[1], detectedFromUrl: true };
  }
  const qidianMatch = input.match(/qidian\.com\/(?:info|book)\/(\d{4,20})/i);
  if (qidianMatch) {
    return { platform: 'qidian', bookId: qidianMatch[1], detectedFromUrl: true };
  }
  const bareMatch = input.match(/(?:^|\D)(\d{4,20})(?:\D|$)/);
  if (bareMatch) {
    return { platform: fallbackPlatform, bookId: bareMatch[1], detectedFromUrl: false };
  }
  return null;
}

export function parseCompetitorChapters(raw: string): BookChapterText[] {
  const trimmed = raw.trim();
  if (!trimmed) return [];

  const headingRe =
    /^(?:#{1,3}\s*)?(第\s*[零一二三四五六七八九十百千\d]+\s*[章集回节话][^\n]*|Chapter\s+\d+[^\n]*)$/gim;
  const matches = Array.from(trimmed.matchAll(headingRe));

  if (matches.length === 0) {
    return [{ n: 1, title: '第1章 竞品开篇', text: trimmed }];
  }

  const chapters: BookChapterText[] = [];
  for (let i = 0; i < matches.length && chapters.length < 3; i++) {
    const start = matches[i].index ?? 0;
    const headingLine = matches[i][1].trim();
    const bodyStart = start + matches[i][0].length;
    const bodyEnd = i + 1 < matches.length ? (matches[i + 1].index ?? trimmed.length) : trimmed.length;
    const body = trimmed.slice(bodyStart, bodyEnd).trim();
    if (!body && !headingLine) continue;
    chapters.push({
      n: chapters.length + 1,
      title: headingLine,
      text: body || headingLine,
    });
  }
  return chapters.length > 0 ? chapters : [{ n: 1, title: '第1章 竞品开篇', text: trimmed }];
}

export default function CustomDissectModal({ initialPlatform, onClose, onBenchmark }: Props) {
  const [tab, setTab] = useState<'id' | 'paste'>('id');
  const [platform, setPlatform] = useState<MarketPlatform>(initialPlatform);
  const [bookInput, setBookInput] = useState('');
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState('');

  const [pasteTitle, setPasteTitle] = useState('');
  const [pasteAuthor, setPasteAuthor] = useState('');
  const [pasteIntro, setPasteIntro] = useState('');
  const [pasteBody, setPasteBody] = useState('');
  const [pasteError, setPasteError] = useState('');

  const parsedTarget = useMemo(
    () => extractMarketBookTarget(bookInput, platform),
    [bookInput, platform],
  );

  const parsedChapters = useMemo(() => parseCompetitorChapters(pasteBody), [pasteBody]);
  const totalChars = useMemo(
    () => pasteBody.replace(/\s+/g, '').length,
    [pasteBody],
  );

  const handleFetchBook = async () => {
    const target = parsedTarget;
    if (!target) {
      setFetchError('请输入 4～20 位数字书号，或直接粘贴七猫 / 番茄 / 起点详情页网址。');
      return;
    }
    setFetchError('');
    setFetching(true);
    try {
      const detail = await fetchMarketBook(target.bookId, 3, target.platform);
      onBenchmark({ ...detail, platform: detail.platform ?? target.platform });
    } catch (err) {
      setFetchError(err instanceof Error ? err.message : '抓取失败，请核对平台和书号，或改用「贴竞品正文」直接拆解');
    } finally {
      setFetching(false);
    }
  };

  const handleSubmitPaste = () => {
    const title = pasteTitle.trim();
    const intro = pasteIntro.trim();
    if (!title) {
      setPasteError('请填写标杆或竞品书名。');
      return;
    }
    if (!intro && parsedChapters.length === 0) {
      setPasteError('请至少粘贴「简介」或「第 1 章开篇正文」，再开始拆解。');
      return;
    }
    if (intro.length + totalChars < 20) {
      setPasteError('文本内容过短，请多补充一些简介或开篇正文以便准确拆解节奏。');
      return;
    }
    setPasteError('');
    const chapters = parsedChapters.length > 0
      ? parsedChapters
      : [{ n: 1, title: '简介与核心设定', text: intro }];
    onBenchmark({
      platform,
      title,
      author: pasteAuthor.trim() || '外部竞品',
      book_id: `custom-${Date.now()}`,
      intro: intro || chapters[0].text.slice(0, 260),
      date: new Date().toISOString().slice(0, 10),
      chapters,
    });
  };

  return (
    <AppModal
      title="指定书号或贴竞品原文拆解"
      description="不限当前榜单排名，可按书号/网址抓取任意榜外作品，或直接粘贴本地/站外竞品正文进行 AI 拆书。"
      size="2xl"
      onClose={onClose}
      closeDisabled={fetching}
      footer={
        tab === 'id' ? (
          <>
            <button type="button" onClick={onClose} disabled={fetching} className="hv2-ghost mk2-sm">
              取消
            </button>
            <button
              type="button"
              onClick={() => void handleFetchBook()}
              disabled={fetching || !bookInput.trim()}
              className="hv2-cta mk2-sm"
            >
              {fetching ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}
              {fetching ? '正在抓取前 3 章…' : '抓取并送入解剖台'}
            </button>
          </>
        ) : (
          <>
            <button type="button" onClick={onClose} className="hv2-ghost mk2-sm">
              取消
            </button>
            <button
              type="button"
              onClick={handleSubmitPaste}
              disabled={!pasteTitle.trim() || (!pasteIntro.trim() && !pasteBody.trim())}
              className="hv2-cta mk2-sm"
            >
              <Sparkles size={13} />
              直接进入解剖台拆解
            </button>
          </>
        )
      }
    >
      <div className="space-y-4">
        <div
          role="tablist"
          aria-label="拆解来源"
          className="inline-flex rounded-lg border border-[var(--c-border)] bg-[var(--c-surface-soft)] p-1 gap-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'id'}
            onClick={() => setTab('id')}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
              tab === 'id'
                ? 'bg-[var(--c-surface)] text-[var(--c-text)] shadow-sm'
                : 'text-[var(--c-text-soft)] hover:text-[var(--c-text)]'
            }`}
          >
            <Globe size={13} />
            按书号 / 链接抓榜外书
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'paste'}
            onClick={() => setTab('paste')}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition ${
              tab === 'paste'
                ? 'bg-[var(--c-surface)] text-[var(--c-text)] shadow-sm'
                : 'text-[var(--c-text-soft)] hover:text-[var(--c-text)]'
            }`}
          >
            <FileText size={13} />
            贴竞品简介 + 开篇正文
          </button>
        </div>

        {tab === 'id' ? (
          <div className="space-y-3">
            <div>
              <div className="mb-1.5 text-xs font-medium text-[var(--c-text-soft)]">平台选择（粘贴详情页链接可自动识别）</div>
              <div className="flex flex-wrap gap-2">
                {PLATFORM_LABELS.map((item) => {
                  const active = (parsedTarget?.detectedFromUrl ? parsedTarget.platform : platform) === item.id;
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setPlatform(item.id)}
                      className={`rounded-md border px-3 py-1 text-xs font-medium transition ${
                        active
                          ? 'border-[var(--c-brand)] bg-[var(--c-brand-soft)] text-[var(--c-brand-hover)]'
                          : 'border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-text-soft)] hover:text-[var(--c-text)]'
                      }`}
                    >
                      {item.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-[var(--c-text)]">书籍链接或数字书号</span>
              <input
                id="custom-book-target"
                type="text"
                className="w-full rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-[13px] text-[var(--c-text)] placeholder:text-[var(--c-text-mute)] focus:border-[var(--c-brand)] focus:outline-none"
                placeholder="例如：1842365445 或 https://www.qimao.com/shuku/1842365445/"
                value={bookInput}
                onChange={(e) => {
                  setBookInput(e.target.value);
                  setFetchError('');
                }}
              />
            </label>

            {parsedTarget && (
              <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface-soft)] px-3 py-2 text-xs text-[var(--c-text-soft)]">
                将按
                <b className="mx-1 text-[var(--c-text)]">
                  {PLATFORM_LABELS.find((p) => p.id === parsedTarget.platform)?.label}
                </b>
                书号
                <code className="mx-1 rounded bg-[var(--c-surface)] px-1.5 py-0.5 text-[var(--c-text)]">
                  {parsedTarget.bookId}
                </code>
                抓取前 3 章并送入 AI 拆解
              </div>
            )}

            {fetchError && (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-400/40 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-300"
              >
                <span className="inline-flex items-center gap-1.5">
                  <TriangleAlert size={13} />
                  {fetchError}
                </span>
                <button
                  type="button"
                  onClick={() => setTab('paste')}
                  className="underline font-medium"
                >
                  改用粘贴原文拆解
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--c-text)]">竞品书名 *</span>
                <input
                  id="custom-paste-title"
                  type="text"
                  className="w-full rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-[13px] text-[var(--c-text)] placeholder:text-[var(--c-text-mute)] focus:border-[var(--c-brand)] focus:outline-none"
                  placeholder="例如：大明倒爷：从卖盐开始"
                  value={pasteTitle}
                  onChange={(e) => {
                    setPasteTitle(e.target.value);
                    setPasteError('');
                  }}
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--c-text)]">作者（选填）</span>
                <input
                  id="custom-paste-author"
                  type="text"
                  className="w-full rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-[13px] text-[var(--c-text)] placeholder:text-[var(--c-text-mute)] focus:border-[var(--c-brand)] focus:outline-none"
                  placeholder="默认记为 外部竞品"
                  value={pasteAuthor}
                  onChange={(e) => setPasteAuthor(e.target.value)}
                />
              </label>
            </div>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-[var(--c-text)]">作品简介 / 核心卖点（建议填写）</span>
              <textarea
                id="custom-paste-intro"
                rows={3}
                className="w-full resize-y rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-[13px] leading-relaxed text-[var(--c-text)] placeholder:text-[var(--c-text-mute)] focus:border-[var(--c-brand)] focus:outline-none"
                placeholder="贴入简介、脑洞卖点、主角金手指或目标受众提示…"
                value={pasteIntro}
                onChange={(e) => {
                  setPasteIntro(e.target.value);
                  setPasteError('');
                }}
              />
            </label>

            <label className="block space-y-1">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-[var(--c-text)]">
                  开篇正文（前 1~3 章，支持「第1章 ...」自动分段）
                </span>
                <span className="inline-flex items-center gap-1 text-[11px] text-[var(--c-text-mute)]">
                  <BookOpen size={11} />
                  已识别 {parsedChapters.length} 章 · {totalChars} 字
                </span>
              </div>
              <textarea
                id="custom-paste-chapters"
                rows={7}
                className="w-full resize-y rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-2 text-[13px] leading-relaxed text-[var(--c-text)] placeholder:text-[var(--c-text-mute)] focus:border-[var(--c-brand)] focus:outline-none"
                placeholder={'第1章 标题...\n正文内容...\n\n第2章 标题...\n正文内容...'}
                value={pasteBody}
                onChange={(e) => {
                  setPasteBody(e.target.value);
                  setPasteError('');
                }}
              />
            </label>

            {pasteError && (
              <div
                role="alert"
                className="flex items-center gap-1.5 rounded-md border border-red-400/40 bg-red-500/10 px-3 py-2 text-xs text-red-600 dark:text-red-300"
              >
                <TriangleAlert size={13} />
                {pasteError}
              </div>
            )}
          </div>
        )}
      </div>
    </AppModal>
  );
}
