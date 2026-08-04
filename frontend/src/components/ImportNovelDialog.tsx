/**
 * 小说拆书导入对话框。
 * 用户粘贴/上传 txt 文本 → 填写基本信息 → 提交后自动拆章 + 后台构建图谱。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { BookOpen, Loader2, Upload, X, AlertTriangle, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { importNovelText } from '../lib/api/stories';
import type { Story } from '../api';

interface Props {
  open: boolean;
  onClose: () => void;
  onImported: (story: Story) => void;
}

const GENRE_OPTIONS = ['玄幻', '都市', '科幻', '历史', '武侠', '仙侠', '悬疑', '言情', '奇幻', '其他'];
const MAX_IMPORT_CHARS = 5_000_000; // 500万字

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

export default function ImportNovelDialog({ open, onClose, onImported }: Props) {
  const [text, setText] = useState('');
  const [title, setTitle] = useState('');
  const [genre, setGenre] = useState('');
  const [era, setEra] = useState('');
  const [description, setDescription] = useState('');
  const [submitting, setSubmitting] = useState(false);
  // 默认开启记忆同步：这是产品核心承诺（导入 → 10 分钟内得到角色/伏笔洞察）
  const [buildGraph, setBuildGraph] = useState(true);
  const [titleTouched, setTitleTouched] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  // 实时识别书籍元信息
  const detectedMeta = useMemo(() => (text ? detectBookMeta(text) : {}), [text]);

  // 自动填充标题（用户未手动改过时）
  useEffect(() => {
    if (!titleTouched && detectedMeta.title) {
      setTitle(detectedMeta.title);
    }
  }, [detectedMeta.title, titleTouched]);

  const handleFileSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (file.size > 50 * 1024 * 1024) {
      toast.error('文件不能超过 50MB');
      return;
    }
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
        // 标题优先用文本内识别的书名（useEffect 处理），此处仅在没识别到时用文件名兜底
        if (!title && !detectBookMeta(content).title) {
          setTitle(file.name.replace(/\.[^.]+$/, ''));
        }

        // 检查字数限制
        if (content.length > MAX_IMPORT_CHARS) {
          toast.error(`文本过长：${content.length.toLocaleString()} 字，上限 ${MAX_IMPORT_CHARS.toLocaleString()} 字`);
        }
      };
      reader.readAsText(file, encoding);
    };

    tryRead('utf-8', 'gbk');
  }, [title]);

  const handleSubmit = useCallback(async () => {
    if (!text.trim()) {
      toast.error('请输入或上传小说文本');
      return;
    }
    if (text.length > MAX_IMPORT_CHARS) {
      toast.error(`文本过长：${text.length.toLocaleString()} 字，上限 ${MAX_IMPORT_CHARS.toLocaleString()} 字`);
      return;
    }
    setSubmitting(true);
    try {
      const result = await importNovelText({
        text: text.trim(),
        title: title.trim() || '导入的小说',
        genre: genre || undefined,
        era: era || undefined,
        description: description || undefined,
        build_graph: buildGraph,
      });
      toast.success(`导入成功，已整理为 ${result.chapter_count} 章`, {
        description: result.graph_building
          ? '作品记忆正在后台同步，完成后可在写作页「设定」查看角色与伏笔'
          : undefined,
      });
      // 把返回结果包装成 Story 对象回调
      onImported({
        id: result.id,
        title: result.title,
        description: result.description,
        genre: genre || '',
        era: era || '',
      } as Story);
      onClose();
    } catch (err: any) {
      toast.error(err?.message || '导入失败');
    } finally {
      setSubmitting(false);
    }
  }, [text, title, genre, era, description, onImported, onClose]);

  if (!open) return null;

  const charCount = text.length;
  const exceedsLimit = charCount > MAX_IMPORT_CHARS;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="relative w-full max-w-2xl max-h-[85vh] bg-white rounded-2xl shadow-2xl flex flex-col overflow-hidden">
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
            <label className="block text-sm font-medium text-stone-600 mb-1.5">
              小说文本
              <span className={`font-normal ml-2 ${exceedsLimit ? 'text-red-500 font-medium' : 'text-stone-400'}`}>
                {charCount > 0 ? `${charCount.toLocaleString()} 字` : ''}
              </span>
            </label>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={'粘贴小说全文，或点击下方按钮上传 .txt 文件…\n\n系统会自动识别章节标题（如"第一章 xxx"、"Chapter 1"等）进行拆分'}
              className="w-full h-48 px-3 py-2.5 text-sm border border-stone-200 rounded-lg resize-none focus:outline-none focus:ring-2 focus:ring-rose-200 focus:border-rose-400 placeholder:text-stone-300"
            />
            <input
              ref={fileRef}
              type="file"
              accept=".txt,.text"
              onChange={handleFileSelect}
              className="hidden"
            />
            <button
              onClick={() => fileRef.current?.click()}
              className="mt-2 inline-flex items-center gap-1.5 text-sm text-stone-500 hover:text-stone-700"
            >
              <Upload size={14} />
              上传 .txt 文件
            </button>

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
              <label className="block text-sm font-medium text-stone-600 mb-1">标题</label>
              <input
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
            disabled={submitting || !text.trim() || exceedsLimit}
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
