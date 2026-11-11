/**
 * 风格模板选择器（三栏目：公开 / 收藏 / 自定义）。
 *
 * 模板作为「风格层」注入写作引擎（叠加在硬约束与记忆层之上，去AI味规则始终生效）。
 * - 公开：官方预设 + 社区公开（他人模板可收藏，不可改）；
 * - 收藏：我收藏的模板；
 * - 自定义：我的模板（可编辑/公开/删除）。
 * 点卡片即应用到当前作品；「使用中」朱批印标记当前模板。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Pencil,
  Plus,
  Search,
  Star,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../../lib/errors';
import AppModal from '../shared/AppModal';
import {
  applyStoryStyleTemplate,
  createPromptTemplate,
  deletePromptTemplate,
  favoritePromptTemplate,
  listPromptTemplates,
  publishPromptTemplate,
  updatePromptTemplate,
  type PromptTemplateItem,
  type TemplateScope,
} from '../../lib/api/promptTemplates';
import './style-template-modal.css';

interface Props {
  storyId: number;
  /** 当前作品已应用的模板 id（null=默认规则） */
  currentTemplateId: number | null;
  /** 应用完成（选中/取消）后通知父级 */
  onApplied: (templateId: number | null, templateName?: string) => void;
  onClose: () => void;
}

type ScopeTab = { key: TemplateScope; label: string };

const TABS: ScopeTab[] = [
  { key: 'public', label: '公开模板' },
  { key: 'favorites', label: '收藏模板' },
  { key: 'mine', label: '自定义模板' },
];

/** 新建/编辑表单数据 */
interface FormState {
  name: string;
  description: string;
  content: string;
  isPublic: boolean;
}

const EMPTY_FORM: FormState = { name: '', description: '', content: '', isPublic: false };
const PAGE_SIZE = 6;
const TYPE_FILTERS = ['全部类型', '懒懒推荐', '男频', '女频', '通用', '短剧', '同人', '双男主'];
const LENGTH_FILTERS = ['全部篇幅', '长篇', '短篇', '短剧'];

export default function StyleTemplateModal({
  storyId,
  currentTemplateId,
  onApplied,
  onClose,
}: Props) {
  const [tab, setTab] = useState<TemplateScope>('public');
  const [items, setItems] = useState<Record<TemplateScope, PromptTemplateItem[]>>({
    public: [],
    favorites: [],
    mine: [],
  });
  const [loading, setLoading] = useState<Record<TemplateScope, boolean>>({
    public: true,
    favorites: false,
    mine: false,
  });
  const [loadErrors, setLoadErrors] = useState<Record<TemplateScope, boolean>>({ public: false, favorites: false, mine: false });
  const [appliedId, setAppliedId] = useState<number | null>(currentTemplateId);
  const [query, setQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('全部类型');
  const [lengthFilter, setLengthFilter] = useState('全部篇幅');
  const [sortMode, setSortMode] = useState<'usage' | 'updated' | 'name'>('usage');
  const [page, setPage] = useState(1);
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const loadTokenRef = useRef<Record<TemplateScope, number>>({ public: 0, favorites: 0, mine: 0 });

  const load = useCallback(async (scope: TemplateScope) => {
    // 每个 scope 独立 token：三个 tab 并发加载时互不竞争，
    // 否则后发的请求会覆盖先发请求的检查，导致数据被丢弃且 loading 永远为 true
    const token = ++loadTokenRef.current[scope];
    setLoading((l) => ({ ...l, [scope]: true }));
    setLoadErrors((e) => ({ ...e, [scope]: false }));
    try {
      const rows = await listPromptTemplates(scope);
      if (token === loadTokenRef.current[scope]) {
        setItems((prev) => ({ ...prev, [scope]: rows }));
      }
    } catch {
      if (token === loadTokenRef.current[scope]) setLoadErrors((e) => ({ ...e, [scope]: true }));
    } finally {
      if (token === loadTokenRef.current[scope]) {
        setLoading((l) => ({ ...l, [scope]: false }));
      }
    }
  }, []);

  useEffect(() => {
    void load('public');
    void load('favorites');
    void load('mine');
  }, [load]);

  const refreshScope = useCallback(
    (scope: TemplateScope) => {
      void load(scope);
    },
    [load],
  );

  // 应用模板：点卡片即生效
  const handleSelect = useCallback(
    async (tpl: PromptTemplateItem) => {
      const prev = appliedId;
      setAppliedId(tpl.id);
      try {
        await applyStoryStyleTemplate(storyId, tpl.id);
        onApplied(tpl.id, tpl.name);
        toast.success(`已应用「${tpl.name}」，下一章按此风格写`);
      } catch (err) {
        setAppliedId(prev);
        toast.error(errorMessage(err, '应用模板失败'));
      }
    },
    [storyId, appliedId, onApplied],
  );

  const handleUnset = useCallback(async () => {
    const prev = appliedId;
    setAppliedId(null);
    try {
      await applyStoryStyleTemplate(storyId, null);
      toast.success('已取消文风模板，回到默认规则');
      onApplied(null);
    } catch (err) {
      setAppliedId(prev);
      toast.error(errorMessage(err, '取消失败'));
    }
  }, [storyId, appliedId, onApplied]);

  const handleDone = useCallback(() => {
    let name: string | undefined;
    if (appliedId != null) {
      for (const rows of Object.values(items)) {
        const found = rows.find((r) => r.id === appliedId);
        if (found) { name = found.name; break; }
      }
    }
    onApplied(appliedId, name);
    onClose();
  }, [appliedId, items, onApplied, onClose]);

  // 收藏/取消收藏
  const handleFavorite = useCallback(
    async (tpl: PromptTemplateItem) => {
      const next = !tpl.favorited;
      const patch = (rows: PromptTemplateItem[]) =>
        rows.map((r) => (r.id === tpl.id ? { ...r, favorited: next } : r));
      // 乐观更新所有栏目
      setItems((prev) => ({
        public: patch(prev.public),
        favorites: next ? prev.favorites : prev.favorites.filter((r) => r.id !== tpl.id),
        mine: patch(prev.mine),
      }));
      try {
        await favoritePromptTemplate(tpl.id, next);
        if (next) toast.success('已收藏，可在「收藏模板」里找到');
      } catch (err) {
        toast.error(errorMessage(err, '收藏失败'));
        refreshScope(tab);
      }
    },
    [tab, refreshScope],
  );

  // 公开/下架
  const handlePublish = useCallback(
    async (tpl: PromptTemplateItem) => {
      const next = !tpl.is_public;
      const patch = (rows: PromptTemplateItem[]) =>
        rows.map((r) => (r.id === tpl.id ? { ...r, is_public: next } : r));
      setItems((prev) => ({ ...prev, mine: patch(prev.mine), public: patch(prev.public) }));
      try {
        await publishPromptTemplate(tpl.id, next);
        toast.success(next ? '已公开到「公开模板」' : '已从公开模板下架');
      } catch (err) {
        toast.error(errorMessage(err, '操作失败'));
        refreshScope('mine');
        refreshScope('public');
      }
    },
    [refreshScope],
  );

  // 删除
  const handleDelete = useCallback(
    async (tpl: PromptTemplateItem) => {
      try {
        await deletePromptTemplate(tpl.id);
        setItems((prev) => ({
          ...prev,
          mine: prev.mine.filter((r) => r.id !== tpl.id),
          favorites: prev.favorites.filter((r) => r.id !== tpl.id),
          public: prev.public.filter((r) => r.id !== tpl.id),
        }));
        toast.success('模板已删除');
      } catch (err) {
        toast.error(errorMessage(err, '删除失败'));
      }
    },
    [],
  );

  // 新建/编辑表单
  const openCreate = () => {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setFormOpen(true);
  };
  const openEdit = (tpl: PromptTemplateItem) => {
    setEditingId(tpl.id);
    setForm({
      name: tpl.name,
      description: tpl.description,
      content: tpl.content,
      isPublic: tpl.is_public,
    });
    setFormOpen(true);
  };
  const saveForm = async () => {
    if (!form.name.trim() || !form.content.trim()) {
      toast.error('名称与内容不能为空');
      return;
    }
    setSaving(true);
    try {
      if (editingId == null) {
        const tpl = await createPromptTemplate({
          name: form.name,
          description: form.description,
          content: form.content,
          is_public: form.isPublic,
        });
        setItems((prev) => ({ ...prev, mine: [tpl, ...prev.mine] }));
        setTab('mine');
        try {
          await applyStoryStyleTemplate(storyId, tpl.id);
          setAppliedId(tpl.id);
          toast.success('已创建并应用');
        } catch {
          toast.error('模板已创建，但应用失败——请在列表中重新应用');
        }
      } else {
        const tpl = await updatePromptTemplate(editingId, {
          name: form.name,
          description: form.description,
          content: form.content,
          is_public: form.isPublic,
        });
        const patch = (rows: PromptTemplateItem[]) =>
          rows.map((r) => (r.id === tpl.id ? tpl : r));
        setItems((prev) => ({ ...prev, mine: patch(prev.mine), public: patch(prev.public) }));
        toast.success('已保存修改');
      }
      setFormOpen(false);
    } catch (err) {
      toast.error(errorMessage(err, '保存失败'));
    } finally {
      setSaving(false);
    }
  };

  const styleOnly = (rows: PromptTemplateItem[]) =>
    rows.filter((r) => !(r.tags || '').split(/[,，]/).map((tag) => tag.trim()).includes('流程模板'));

  const filtered = (rows: PromptTemplateItem[]) => {
    const q = query.trim();
    const result = styleOnly(rows).filter((r) => {
      const tags = (r.tags || '').split(/[,，]/).map((tag) => tag.trim());
      if (q && !r.name.includes(q) && !r.description.includes(q) && !tags.some((tag) => tag.includes(q))) {
        return false;
      }
      if (typeFilter === '懒懒推荐' && !tags.includes('懒懒推荐')) return false;
      if (typeFilter !== '全部类型' && typeFilter !== '懒懒推荐' && !tags.includes(typeFilter)) {
        return false;
      }
      if (lengthFilter !== '全部篇幅') {
        const length = tags.includes('短剧') ? '短剧' : tags.includes('短篇') ? '短篇' : '长篇';
        if (length !== lengthFilter) return false;
      }
      return true;
    });
    if (sortMode === 'name') {
      result.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'));
    } else if (sortMode === 'updated') {
      result.sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || ''));
    } else {
      result.sort((a, b) => b.usage_count - a.usage_count);
    }
    return result;
  };

  const counts = {
    public: styleOnly(items.public).length,
    favorites: styleOnly(items.favorites).length,
    mine: styleOnly(items.mine).length,
  };
  const filteredRows = filtered(items[tab]);
  const pageCount = Math.max(1, Math.ceil(filteredRows.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const pageRows = filteredRows.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);

  useEffect(() => {
    setPage(1);
  }, [tab, query, typeFilter, lengthFilter, sortMode]);

  return (
    <AppModal title="叠加模板" description="可选：在写章文风上叠加一套风格指令；不选则只使用基础文风。" mascot onClose={onClose} size="3xl" className="stm-modal" closeDisabled={saving}
      footer={<div className="stm-ft">
        <span className="stm-ft-note">
          <b>没有选中模板？</b> 默认只用内置去AI味规则写作，不叠加风格指令。
        </span>
        <span className="flex-1" />
        <button className="stm-btn ghost-danger" onClick={handleUnset} disabled={appliedId == null}>
          取消当前模板
        </button>
        <button className="stm-btn primary" onClick={handleDone}>
          完成
        </button>
      </div>}
    >
      {/* Tab */}
      <div className="stm-tabs" role="tablist" aria-label="模板栏目">
        {TABS.map((t) => (
          <button
            key={t.key}
            role="tab"
            aria-selected={tab === t.key}
            className={`stm-tab ${tab === t.key ? 'on' : ''}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
            <span className="stm-num">{counts[t.key]}</span>
          </button>
        ))}
      </div>

      {/* 内容 */}
      <div className="stm-bd">
        {/* 搜索（公开/收藏栏目） */}
        <div className="stm-toolbar">
          <span className="stm-search">
            <Search size={13} />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索模板名、标签…"
              aria-label="搜索模板"
            />
          </span>
          <select
            className="stm-sort"
            value={typeFilter}
            onChange={(e) => setTypeFilter(e.target.value)}
            aria-label="模板类型"
          >
            {TYPE_FILTERS.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <select
            className="stm-sort"
            value={lengthFilter}
            onChange={(e) => setLengthFilter(e.target.value)}
            aria-label="模板篇幅"
          >
            {LENGTH_FILTERS.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <select
            className="stm-sort"
            value={sortMode}
            onChange={(e) => setSortMode(e.target.value as typeof sortMode)}
            aria-label="排序方式"
          >
            <option value="usage">按使用次数</option>
            <option value="updated">最近更新</option>
            <option value="name">按名称</option>
          </select>
        </div>

        {loading[tab] ? (
          <div className="stm-empty">
            <Loader2 size={16} className="animate-spin text-[var(--c-text-mute)]" />
          </div>
        ) : loadErrors[tab] ? (
          <div className="stm-empty" role="alert"><p className="text-sm text-red-700">模板加载失败。</p><button className="popup-secondary mt-4" onClick={() => refreshScope(tab)}>重新读取</button></div>
        ) : filteredRows.length === 0 ? (
          <div className="stm-empty bordered">
            <div className="stm-empty-t1">
              {tab === 'favorites' ? '还没有收藏' : tab === 'mine' ? '还没有自定义模板' : '暂无模板'}
            </div>
            <div className="stm-empty-t2">
              {tab === 'favorites'
                ? '去「公开模板」逛逛，点星标收藏，写作时直接选用。'
                : tab === 'mine'
                  ? '点下方「新建模板」，把你要的文风写成指令。'
                  : '官方模板随产品更新。'}
            </div>
          </div>
        ) : (
          <div className="stm-grid">
            {pageRows.map((tpl) => (
              <TemplateCard
                key={tpl.id}
                tpl={tpl}
                applied={appliedId === tpl.id}
                mine={tab === 'mine'}
                onSelect={() => handleSelect(tpl)}
                onFavorite={() => handleFavorite(tpl)}
                onEdit={() => openEdit(tpl)}
                onPublish={() => handlePublish(tpl)}
                onDelete={() => handleDelete(tpl)}
              />
            ))}
          </div>
        )}

        {/* 自定义栏目：新建 + 表单 */}
        {tab === 'mine' && (
          <>
            {!formOpen && (
              <div className="stm-mine-row">
                <button className="stm-btn" onClick={openCreate}>
                  <Plus size={13} /> 新建模板
                </button>
              </div>
            )}
            {formOpen && (
              <div className="stm-form">
                <div>
                  <label htmlFor="stm-name">模板名称</label>
                  <input
                    id="stm-name"
                    value={form.name}
                    onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                    placeholder="如：悬疑·冷色调短句"
                  />
                </div>
                <div>
                  <label htmlFor="stm-desc">一句话简介（可选）</label>
                  <input
                    id="stm-desc"
                    value={form.description}
                    onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
                    placeholder="写给谁看、什么感觉"
                  />
                </div>
                <div>
                  <label htmlFor="stm-content">文风模板内容</label>
                  <textarea
                    id="stm-content"
                    value={form.content}
                    onChange={(e) => setForm((f) => ({ ...f, content: e.target.value }))}
                    placeholder={'把文风要求写成写作指令，如：\n- 对话占比 70% 以上，短句发力\n- 情绪用动作和对话带出，不写直白心理\n- 每章结尾留一句未说完的话'}
                  />
                </div>
                <div className="stm-form-row">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={form.isPublic}
                    className={`stm-switch ${form.isPublic ? 'on' : ''}`}
                    onClick={() => setForm((f) => ({ ...f, isPublic: !f.isPublic }))}
                    aria-label="公开到社区"
                  />
                  <span>公开到「公开模板」栏目，其他作者可以收藏使用</span>
                </div>
                <div className="stm-form-actions">
                  <button
                    className="stm-btn"
                    onClick={() => {
                      setFormOpen(false);
                      setEditingId(null);
                    }}
                  >
                    取消
                  </button>
                  <button className="stm-btn primary" onClick={saveForm} disabled={saving}>
                    {saving && <Loader2 size={12} className="animate-spin" />}
                    {editingId == null ? '保存并应用' : '保存修改'}
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {!loading[tab] && !loadErrors[tab] && filteredRows.length > 0 && (
        <nav className="stm-pager" aria-label="模板分页">
          <button
            type="button"
            className="stm-page-arrow"
            aria-label="上一页"
            disabled={currentPage === 1}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
          >
            <ChevronLeft size={14} />
          </button>
          {Array.from({ length: pageCount }, (_, index) => index + 1).map((pageNumber) => (
            <button
              key={pageNumber}
              type="button"
              className={`stm-page-number ${currentPage === pageNumber ? 'on' : ''}`}
              aria-current={currentPage === pageNumber ? 'page' : undefined}
              onClick={() => setPage(pageNumber)}
            >
              {pageNumber}
            </button>
          ))}
          <button
            type="button"
            className="stm-page-arrow"
            aria-label="下一页"
            disabled={currentPage === pageCount}
            onClick={() => setPage((value) => Math.min(pageCount, value + 1))}
          >
            <ChevronRight size={14} />
          </button>
        </nav>
      )}

    </AppModal>
  );
}

// ─── 模板卡片 ──────────────────────────────────────
function TemplateCard({
  tpl,
  applied,
  mine,
  onSelect,
  onFavorite,
  onEdit,
  onPublish,
  onDelete,
}: {
  tpl: PromptTemplateItem;
  applied: boolean;
  mine: boolean;
  onSelect: () => void;
  onFavorite: () => void;
  onEdit: () => void;
  onPublish: () => void;
  onDelete: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const tags = (tpl.tags || '').split(/[,，]/).map((t) => t.trim()).filter(Boolean);
  const recommended = tags.includes('懒懒推荐');

  return (
    <div
      className={`stm-tpl ${applied ? 'on' : ''}`}
      role="radio"
      aria-checked={applied}
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelect();
        }
      }}
    >
      {applied && <span className="stm-stamp">使用中</span>}
      <span className="stm-radio" aria-hidden="true" />
      <div className="stm-tpl-meta">
        <div className="stm-tpl-name">
          {tpl.name}
          {recommended && <span className="stm-rec">懒懒推荐</span>}
          <span className={`stm-kind ${tpl.kind} ${tpl.kind === 'custom' && tpl.is_public ? 'public' : ''}`}>
            {tpl.kind === 'official' ? '官方' : tpl.is_public ? '社区公开' : '自定义'}
          </span>
        </div>
        {tpl.description && <div className="stm-tpl-desc">{tpl.description}</div>}
        {tags.length > 0 && (
          <div className="stm-tags">
            {tags.slice(0, 4).map((tag) => (
              <span key={tag} className="stm-tag">{tag}</span>
            ))}
          </div>
        )}
        <div className="stm-tpl-line">
          <span>
            {tpl.author_name} · 被使用 {tpl.usage_count} 次
            {mine && tpl.created_at ? ` · 创建于 ${tpl.created_at.slice(0, 10)}` : ''}
          </span>
          {mine ? (
            <span className="stm-mine-actions" onClick={(e) => e.stopPropagation()}>
              <button onClick={onEdit} title="编辑" aria-label="编辑"><Pencil size={12} /></button>
              <button
                onClick={onPublish}
                title={tpl.is_public ? '从公开下架' : '公开到社区'}
                aria-label={tpl.is_public ? '下架' : '公开'}
                className={tpl.is_public ? 'on' : ''}
              >
                {tpl.is_public ? '已公开' : '公开'}
              </button>
              <button onClick={onDelete} title="删除" aria-label="删除" className="danger">
                <Trash2 size={12} />
              </button>
            </span>
          ) : (
            <button
              className="stm-view"
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setExpanded((v) => !v);
              }}
            >
              {expanded ? '收起内容' : '查看内容'}
              <ChevronDown size={11} className={expanded ? 'rotated' : ''} />
            </button>
          )}
        </div>
        {(expanded || mine) && (
          <div className="stm-tpl-full">{tpl.content}</div>
        )}
      </div>
      {!mine && (
        <button
          className={`stm-fav ${tpl.favorited ? 'on' : ''}`}
          aria-label={tpl.favorited ? '取消收藏' : '收藏'}
          title={tpl.favorited ? '取消收藏' : '收藏'}
          onClick={(e) => {
            e.stopPropagation();
            onFavorite();
          }}
        >
          <Star size={14} fill={tpl.favorited ? 'currentColor' : 'none'} strokeWidth={1.8} />
        </button>
      )}
    </div>
  );
}
