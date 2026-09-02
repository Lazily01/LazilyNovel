/**
 * 小说拆书导入对话框。
 * 用户粘贴/上传 txt 文本 → 填写基本信息 → 提交后自动拆章 + 后台构建图谱。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, BookOpen, ImagePlus, Loader2, Sparkles, Trash2, Upload, X } from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../lib/errors';
import { importNovelFile, importNovelText, uploadStoryCover } from '../lib/api/stories';
import { generateOutline, parseOutlineText, parseBibleText } from '../lib/api/outlines';
import type { Story } from '../lib/api';

interface Props {
  open: boolean;
  onClose: () => void;
  onImported: (story: Story) => void;
}

const GENRE_OPTIONS = ['玄幻', '都市', '科幻', '历史', '武侠', '仙侠', '悬疑', '言情', '奇幻', '其他'];
const MAX_IMPORT_CHARS = 10_000_000; // 1000万字

interface BookMeta {
  title?: string;
  author?: string;
  description?: string;
}

/**
 * 前端轻量元信息识别（与后端 _extract_book_metadata 逻辑一致）。
 * 仅扫描开头 1000 字，实时给用户预览反馈。
 */
function detectBookMeta(text: string): BookMeta {
  const head = text.slice(0, 1000);
  const meta: BookMeta = {};

  const titleMatch = head.match(/《([^》]{1,60})》/);
  if (titleMatch) meta.title = titleMatch[1].trim();

  const authorMatch = head.match(/(?:作者|著者|作\s*者)\s*[:：]\s*([^\s，,。；;\n]{1,30})/);
  if (authorMatch) meta.author = authorMatch[1].trim();

  const descMarkers = ['内容简介', '内容介绍', '作品简介', '故事简介', '内容梗概', '简介'];
  for (const marker of descMarkers) {
    const idx = head.indexOf(marker);
    if (idx === -1) continue;
    const after = head.slice(idx + marker.length).replace(/^[：:\s\n]+/, '');
    const lines: string[] = [];
    for (const raw of after.split('\n')) {
      const line = raw.trim();
      if (!line) { if (lines.length) break; continue; }
      if (/下载|整理|论坛|免责|版权|转载|首发/.test(line)) break;
      lines.push(line);
      if (lines.join('').length > 300) break;
    }
    const desc = lines.join('').trim();
    if (desc) meta.description = desc.slice(0, 500);
    break;
  }

  return meta;
}

function titleFromFilename(filename: string): string {
  return filename
    .replace(/\.[^.]+$/, '')
    .replace(/[_.-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 120);
}

export default function ImportNovelDialog({ open, onClose, onImported }: Props) {
  const [text, setText] = useState('');
  const [title, setTitle] = useState('');
  const [genre, setGenre] = useState('');
  const [era, setEra] = useState('');
  const [description, setDescription] = useState('');
  const [submitting, setSubmitting] = useState(false);
  // 默认开启记忆同步：这是产品核心承诺（导入 → 10 分钟内得到角色/伏笔洞察）
  const [buildGraph, setBuildGraph] = useState(true);
  const [outline, setOutline] = useState('');
  const [autoGenOutline, setAutoGenOutline] = useState(false);
  /** AI 解析任意格式大纲的产物（JSON），优先于原始文本提交 */
  const [parsedOutlineJson, setParsedOutlineJson] = useState<string | null>(null);
  const [parsedOutlineSummary, setParsedOutlineSummary] = useState('');
  const [parsingOutline, setParsingOutline] = useState(false);
  /** 设定材料（宪章/角色/伏笔）→ 故事圣经 */
  const [bibleMaterials, setBibleMaterials] = useState('');
  const [parsedBible, setParsedBible] = useState<Record<string, unknown> | null>(null);
  const [parsedBibleSummary, setParsedBibleSummary] = useState('');
  const [parsingBible, setParsingBible] = useState(false);
  const [titleTouched, setTitleTouched] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const coverRef = useRef<HTMLInputElement>(null);
  /** 已选择的电子书文件（非 txt 时走文件上传接口，不读入 textarea） */
  const [ebookFile, setEbookFile] = useState<File | null>(null);
  const [coverDataUrl, setCoverDataUrl] = useState<string | null>(null);
  const [coverFilename, setCoverFilename] = useState('');

  // M21：打开时重置全部表单状态（组件常驻挂载，关闭后 state 仍保留，
  // 重开时 titleTouched 仍为 true 会使标题自动填充失效）
  useEffect(() => {
    if (!open) return;
    setText('');
    setTitle('');
    setGenre('');
    setEra('');
    setDescription('');
    setBuildGraph(true);
    setOutline('');
    setAutoGenOutline(false);
    setTitleTouched(false);
    setEbookFile(null);
    setCoverDataUrl(null);
    setCoverFilename('');
  }, [open]);

  // 实时识别书籍元信息
  const detectedMeta = useMemo(() => (text ? detectBookMeta(text) : {}), [text]);

  // 自动填充标题（用户未手动改过时）
  useEffect(() => {
    if (!titleTouched && detectedMeta.title) {
      setTitle(detectedMeta.title);
    }
  }, [detectedMeta.title, titleTouched]);

  const handleParseOutline = async () => {
    if (!outline.trim() || parsingOutline) return;
    setParsingOutline(true);
    try {
      const res = await parseOutlineText(outline);
      setParsedOutlineJson(JSON.stringify(res.volumes));
      setParsedOutlineSummary(`${res.volume_count} 卷 · ${res.chapter_count} 章`);
      toast.success('大纲解析完成', { description: `识别出 ${res.volume_count} 卷 ${res.chapter_count} 章，将以结构化大纲导入` });
    } catch (err) {
      toast.error('大纲解析失败', { description: errorMessage(err, '请重试，或直接导入（按行存储）') });
    } finally {
      setParsingOutline(false);
    }
  };

  const handleParseBible = async () => {
    if (!bibleMaterials.trim() || parsingBible) return;
    setParsingBible(true);
    try {
      const res = await parseBibleText(bibleMaterials);
      setParsedBible(res.bible);
      setParsedBibleSummary(
        [
          res.protagonist ? '主角卡' : '',
          res.world_rules_count ? `${res.world_rules_count} 条铁律` : '',
          res.cast_count ? `${res.cast_count} 个配角` : '',
          res.foreshadowing_count ? `${res.foreshadowing_count} 条伏笔` : '',
        ].filter(Boolean).join(' · ') || '已整理',
      );
      toast.success('设定材料整理完成', { description: '导入后写入故事圣经，续写时自动注入' });
    } catch (err) {
      toast.error('设定材料整理失败', { description: errorMessage(err, '请重试') });
    } finally {
      setParsingBible(false);
    }
  };

  const handleFileSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (file.size > 500 * 1024 * 1024) {
      toast.error('文件不能超过 500MB');
      return;
    }
    // epub / mobi / azw3：直接上传原文件，由后端结构拆章（免去前端解析）
    const suffix = file.name.split('.').pop()?.toLowerCase() ?? '';
    if (suffix !== 'txt' && suffix !== 'text') {
      setEbookFile(file);
      setText('');
      if (!titleTouched) setTitle(titleFromFilename(file.name));
      return;
    }
    setEbookFile(null);
    if (!titleTouched) setTitle(titleFromFilename(file.name));
    if (file.size > 5 * 1024 * 1024) {
      toast.info('大文件读取中，请稍候…');
    }

    // 自动检测编码：先 UTF-8，乱码则用 GBK
    const tryRead = (encoding: string, fallback?: string) => {
      const reader = new FileReader();
      reader.onload = (ev) => {
        const content = ev.target?.result;
        if (typeof content !== 'string') return;
        // 检测乱码：如果出现大量 Unicode 替换字符（U+FFFD），说明编码不对
        const garbageRatio = (content.match(/\ufffd/g) || []).length / content.length;
        if (garbageRatio > 0.01 && fallback) {
          // 乱码比例超过1%，用备用编码重读
          tryRead(fallback);
          return;
        }
        setText(content);
        // 检查字数限制
        if (content.length > MAX_IMPORT_CHARS) {
          toast.error(`文本过长：${content.length.toLocaleString()} 字，上限 ${MAX_IMPORT_CHARS.toLocaleString()} 字`);
        }
      };
      reader.readAsText(file, encoding);
    };

    tryRead('utf-8', 'gbk');
  }, [titleTouched]);

  const handleCoverSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    if (!file.type.startsWith('image/')) {
      toast.error('封面必须是图片文件');
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      toast.error('封面不能超过 10MB');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = reader.result;
      if (typeof dataUrl !== 'string') {
        toast.error('读取封面失败');
        return;
      }
      setCoverDataUrl(dataUrl);
      setCoverFilename(file.name);
    };
    reader.onerror = () => toast.error('读取封面失败');
    reader.readAsDataURL(file);
  }, []);

  const handleSubmit = useCallback(async () => {
    if (!text.trim() && !ebookFile) {
      toast.error('请输入或上传小说文本 / 电子书');
      return;
    }
    if (text.length > MAX_IMPORT_CHARS) {
      toast.error(`文本过长：${text.length.toLocaleString()} 字，上限 ${MAX_IMPORT_CHARS.toLocaleString()} 字`);
      return;
    }
    setSubmitting(true);
    try {
      const common = {
        // 自动填充的标题也随提交带上：粘贴/TXT 模式没有内置元数据可兜底，
        // 后端只在 title 为空或"导入的小说"时才走提取/文件名/占位链。
        title: title.trim() || undefined,
        genre: genre || undefined,
        era: era || undefined,
        description: description || undefined,
        build_graph: buildGraph,
        outline: (parsedOutlineJson ?? outline.trim()) || undefined,
        bible: parsedBible ?? undefined,
      };
      const result = ebookFile
        ? await importNovelFile(ebookFile, common)
        : await importNovelText({ text: text.trim(), ...common });

      // 导入后 AI 生成大纲（用户勾选且没手动输入大纲时）
      if (autoGenOutline && !outline.trim()) {
        try {
          await generateOutline(result.id, {
            title: result.title || title,
            description: description || result.description || '',
            genre: genre || '',
            era: era || '',
          });
          toast.success('大纲已生成', { description: '可在写作页「分析 -> 大纲偏离」查看' });
        } catch {
          toast.warning('大纲生成失败', { description: '可稍后在写作页手动生成' });
        }
      }
      let coverImage: string | null = null;
      if (coverDataUrl) {
        try {
          const cover = await uploadStoryCover(result.id, coverDataUrl);
          coverImage = cover.cover_image;
        } catch (err) {
          toast.warning('小说已导入，但封面上传失败', { description: errorMessage(err, '请稍后在书架重新上传') });
        }
      }
      const volumeSummary = result.volume_count && result.volume_count > 1
        ? `${result.volume_count} 卷、`
        : '';
      toast.success(`导入成功，已整理为 ${volumeSummary}${result.chapter_count} 章`, {
        description: result.graph_building
          ? '作品记忆正在后台同步，完成后可在「设定」页查看角色与伏笔'
          : '未同步作品记忆：随时可去左侧「设定」页 → 同步记忆 → 同步整部作品',
      });
      // 把返回结果包装成 Story 对象回调
      onImported({
        id: result.id,
        title: result.title,
        description: result.description,
        genre: genre || '',
        era: era || '',
        cover_image: coverImage ?? result.cover_image ?? null,
        created_at: result.created_at ?? new Date().toISOString(),
      } as Story);
      setText('');
      setTitle('');
      setGenre('');
      setEra('');
      setDescription('');
      setOutline('');
      setAutoGenOutline(false);
      setTitleTouched(false);
      setEbookFile(null);
      setCoverDataUrl(null);
      setCoverFilename('');
      onClose();
    } catch (err) {
      toast.error(errorMessage(err, '导入失败'));
    } finally {
      setSubmitting(false);
    }
  }, [text, title, titleTouched, genre, era, description, ebookFile, buildGraph, outline, parsedOutlineJson, parsedBible, autoGenOutline, coverDataUrl, onImported, onClose]);

  if (!open) return null;

  const charCount = text.length;
  const exceedsLimit = charCount > MAX_IMPORT_CHARS;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="relative w-full max-w-2xl max-h-[85vh] bg-white rounded-xl shadow-2xl flex flex-col overflow-hidden">
        {/* 头部 */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-stone-100">
          <div className="flex items-center gap-2">
            <BookOpen size={20} className="text-rose-600" />
            <h2 className="text-lg font-semibold text-stone-800">导入长篇</h2>
          </div>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-stone-100 text-stone-400">
            <X size={18} />
          </button>
        </div>

        {/* 内容 */}
        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-4">
          {/* 文本输入区 */}
          <div>
            <label htmlFor="import-novel-text" className="block text-sm font-medium text-stone-600 mb-1.5">
              小说文本
              <span className={`font-normal ml-2 ${exceedsLimit ? 'text-red-500 font-medium' : 'text-stone-400'}`}>
                {charCount > 0 ? `${charCount.toLocaleString()} 字` : ''}
              </span>
            </label>
            <textarea
              id="import-novel-text"
              value={text}
              onChange={(e) => { setText(e.target.value); if (ebookFile) setEbookFile(null); }}
              placeholder={'粘贴小说全文，或点击下方按钮上传 .txt / .epub / .mobi / .azw3 文件…\n\n系统会自动识别章节标题（如"第一章 xxx"）进行拆分；电子书则按原书目录结构拆章'}
              className="w-full h-48 px-3 py-2.5 text-sm border border-stone-200 rounded-lg resize-none focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
            />
            <input
              ref={fileRef}
              type="file"
              accept=".txt,.text,.epub,.mobi,.azw3"
              aria-label="上传小说文件"
              onChange={handleFileSelect}
              className="hidden"
            />
            <button
              onClick={() => fileRef.current?.click()}
              className="mt-2 inline-flex items-center gap-1.5 text-sm text-stone-500 hover:text-stone-700"
            >
              <Upload size={14} />
              上传文件（txt / epub / mobi / azw3）
            </button>

            {/* 电子书已选择：显示文件名，隐藏文本区内容 */}
            {ebookFile && (
              <div className="mt-3 flex items-start gap-2 px-3 py-2.5 bg-emerald-50 border border-emerald-200 rounded-lg text-xs text-emerald-800">
                <BookOpen size={14} className="shrink-0 mt-0.5 text-emerald-500" />
                <div className="space-y-0.5 min-w-0">
                  <p className="font-medium">已选择电子书：{ebookFile.name}</p>
                  <p>将按原书目录结构拆章（无需手动粘贴文本）</p>
                </div>
              </div>
            )}

            {/* 自动识别的书籍元信息 */}
            {(detectedMeta.title || detectedMeta.author || detectedMeta.description) && (
              <div className="mt-3 flex items-start gap-2 px-3 py-2.5 bg-emerald-50 border border-emerald-200 rounded-lg text-xs text-emerald-800">
                <Sparkles size={14} className="shrink-0 mt-0.5 text-emerald-500" />
                <div className="space-y-0.5 min-w-0">
                  <p className="font-medium">已自动识别书籍信息（开头的简介页将不计入正文）</p>
                  {detectedMeta.title && <p>书名：<span className="font-medium">{detectedMeta.title}</span></p>}
                  {detectedMeta.author && <p>作者：<span className="font-medium">{detectedMeta.author}</span></p>}
                  {detectedMeta.description && (
                    <p className="truncate">简介：{detectedMeta.description}</p>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* 基本信息 */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="import-novel-title" className="block text-sm font-medium text-stone-600 mb-1">标题</label>
              <input
                id="import-novel-title"
                value={title}
                onChange={(e) => { setTitle(e.target.value); setTitleTouched(true); }}
                placeholder="小说名称"
                className="w-full px-3 py-2 text-sm border border-stone-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-stone-600 mb-1">时代</label>
              <input
                value={era}
                onChange={(e) => setEra(e.target.value)}
                placeholder="如：现代、古代、未来"
                className="w-full px-3 py-2 text-sm border border-stone-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
              />
            </div>
          </div>

          <div>
            <label className="block text-sm font-medium text-stone-600 mb-1.5">类型</label>
            <div className="flex flex-wrap gap-2">
              {GENRE_OPTIONS.map((g) => (
                <button
                  key={g}
                  onClick={() => setGenre(genre === g ? '' : g)}
                  className={`px-3 py-1.5 text-xs rounded-full border transition ${
                    genre === g
                      ? 'bg-rose-50 border-rose-300 text-rose-700'
                      : 'border-stone-200 text-stone-500 hover:border-stone-300'
                  }`}
                >
                  {g}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-sm font-medium text-stone-600 mb-1">简介</label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="可选，帮助 AI 更好地理解小说"
              className="w-full px-3 py-2 text-sm border border-stone-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
            />
          </div>

          {/* 大纲 */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label htmlFor="import-novel-outline" className="block text-sm font-medium text-stone-600">
                大纲（可选）
                <span className="font-normal ml-2 text-stone-400">粘贴任意格式，AI 解析成卷章结构</span>
              </label>
              <button
                onClick={() => void handleParseOutline()}
                disabled={!outline.trim() || parsingOutline}
                className="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700 disabled:opacity-40"
                title="用 AI 把任意格式大纲解析成结构化卷章（导入后「大纲偏离」检测更准）"
              >
                {parsingOutline ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                {parsingOutline ? '解析中…' : 'AI 解析'}
              </button>
            </div>
            <textarea
              id="import-novel-outline"
              value={outline}
              onChange={(e) => {
                setOutline(e.target.value);
                setParsedOutlineJson(null);
                setParsedOutlineSummary('');
              }}
              placeholder={'可选，粘贴大纲文本（任意格式）…\n如：\n第一卷 觉醒\n  第1章 主角发现身世秘密\n  第2章 与反派初次交锋\n第二卷 风云\n  …\n\n点击「AI 解析」识别为卷章结构；不解析则按行导入'}
              className="w-full h-24 px-3 py-2.5 text-sm border border-stone-200 rounded-lg resize-none focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
            />
            {parsedOutlineSummary && (
              <div className="mt-2 flex items-center gap-1.5 px-3 py-2 bg-emerald-50 border border-emerald-200 rounded-lg text-xs text-emerald-800">
                <Sparkles size={13} className="shrink-0 text-emerald-500" />
                已解析为结构化大纲：<b>{parsedOutlineSummary}</b>，导入后写入作品大纲树
              </div>
            )}
            <label className="flex items-start gap-2 mt-2 cursor-pointer">
              <input
                type="checkbox"
                checked={autoGenOutline}
                onChange={(e) => setAutoGenOutline(e.target.checked)}
                disabled={!!outline.trim()}
                className="mt-0.5 accent-rose-600"
              />
              <span className={`text-xs ${outline.trim() ? 'text-stone-300' : 'text-stone-500'}`}>
                导入后用 AI 自动生成大纲
                {outline.trim() && <span className="ml-1 text-stone-300">（已手动输入大纲，无需生成）</span>}
              </span>
            </label>
          </div>

          {/* 设定材料（故事圣经） */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label htmlFor="import-novel-bible" className="block text-sm font-medium text-stone-600">
                设定材料（可选）
                <span className="font-normal ml-2 text-stone-400">设定宪章 / 角色档案 / 伏笔账本，任意格式</span>
              </label>
              <button
                onClick={() => void handleParseBible()}
                disabled={!bibleMaterials.trim() || parsingBible}
                className="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700 disabled:opacity-40"
                title="用 AI 把设定材料整理成故事圣经（续写时自动注入防跑偏）"
              >
                {parsingBible ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                {parsingBible ? '整理中…' : 'AI 整理'}
              </button>
            </div>
            <textarea
              id="import-novel-bible"
              value={bibleMaterials}
              onChange={(e) => {
                setBibleMaterials(e.target.value);
                setParsedBible(null);
                setParsedBibleSummary('');
              }}
              placeholder={'可选，粘贴设定材料（任意格式）…\n如：设定宪章、角色DNA档案、伏笔账本、世界观规则。\n点击「AI 整理」结构化后随书导入，续写时自动注入'}
              className="w-full h-20 px-3 py-2.5 text-sm border border-stone-200 rounded-lg resize-none focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
            />
            {parsedBibleSummary && (
              <div className="mt-2 flex items-center gap-1.5 px-3 py-2 bg-emerald-50 border border-emerald-200 rounded-lg text-xs text-emerald-800">
                <Sparkles size={13} className="shrink-0 text-emerald-500" />
                已整理为故事圣经：<b>{parsedBibleSummary}</b>
              </div>
            )}
          </div>

          {/* 封面 */}
          <div>
            <label className="block text-sm font-medium text-stone-600 mb-1.5">封面（可选）</label>
            <input
              ref={coverRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              aria-label="上传封面图片"
              onChange={handleCoverSelect}
              className="hidden"
            />
            {coverDataUrl ? (
              <div className="flex items-center gap-3 rounded-lg border border-stone-200 bg-stone-50 p-2.5">
                <img
                  src={coverDataUrl}
                  alt="小说封面预览"
                  className="h-20 w-14 rounded-md object-cover border border-stone-200 bg-white"
                />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-xs font-medium text-stone-700">{coverFilename}</p>
                  <p className="mt-1 text-[10px] text-stone-400">导入完成后会自动保存到这部小说</p>
                </div>
                <button
                  type="button"
                  onClick={() => { setCoverDataUrl(null); setCoverFilename(''); }}
                  className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-stone-400 hover:bg-white hover:text-rose-600"
                  title="移除封面"
                  aria-label="移除封面"
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => coverRef.current?.click()}
                className="flex w-full items-center justify-center gap-2 rounded-lg border border-dashed border-stone-300 px-3 py-3 text-xs text-stone-500 transition hover:border-rose-300 hover:bg-rose-50/40 hover:text-rose-700"
              >
                <ImagePlus size={15} />
                上传小说封面（PNG / JPG / WEBP，最大 10MB）
              </button>
            )}
          </div>

          {/* 字数超限警告 */}
          {exceedsLimit && (
            <div className="flex items-center gap-2 px-4 py-3 bg-red-50 border border-red-200 rounded-lg text-sm text-red-700">
              <AlertTriangle size={16} className="shrink-0" />
              <span>小说内容超过 {MAX_IMPORT_CHARS.toLocaleString()} 字限制（当前 {charCount.toLocaleString()} 字），暂时不支持导入。</span>
            </div>
          )}

          {/* 流程说明 */}
          <div className="bg-stone-50 rounded-lg px-4 py-3 text-xs text-stone-500 space-y-1">
            <p className="font-medium text-stone-600">导入后将自动完成：</p>
            <p>1. 智能拆章 — 识别"第X章"等章节标题自动分段</p>
            <p>2. 排版规范化 — 合并碎行、清理多余标点、段落缩进</p>

            <label className="flex items-start gap-2 mt-2 pt-2 border-t border-stone-200 cursor-pointer">
              <input
                type="checkbox"
                checked={buildGraph}
                onChange={(e) => setBuildGraph(e.target.checked)}
                className="mt-0.5 accent-emerald-600"
              />
              <span>
                <span className="text-stone-600 font-medium">导入后同步作品记忆</span>
                <span className="block text-stone-400">整理角色、关系、地点与伏笔（会调用已配置的文本模型）</span>
              </span>
            </label>
          </div>
        </div>

        {/* 底部 */}
        <div className="flex items-center justify-end gap-3 px-6 py-4 border-t border-stone-100">
          <button
            onClick={onClose}
            className="px-4 py-2 text-sm text-stone-500 hover:text-stone-700 rounded-lg hover:bg-stone-50"
          >
            取消
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitting || (!text.trim() && !ebookFile) || exceedsLimit}
            className="inline-flex items-center gap-1.5 px-5 py-2 text-sm font-medium text-white bg-rose-600 rounded-lg hover:bg-rose-700 disabled:opacity-50 disabled:cursor-not-allowed transition"
          >
            {submitting ? <Loader2 size={14} className="animate-spin" /> : <BookOpen size={14} />}
            {submitting ? '导入中…' : '开始导入'}
          </button>
        </div>
      </div>
    </div>
  );
}
