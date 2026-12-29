/** Service connections own credentials; child endpoint IDs remain stable for task/chat routing. */
import { Fragment } from 'react';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Select } from 'radix-ui';
import {
  Activity,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Download,
  Eye,
  EyeOff,
  Gauge,
  KeyRound,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
  XCircle,
  Zap,
} from 'lucide-react';
import { toast } from 'sonner';
import { errorMessage } from '../lib/errors';
import {
  fetchMe,
  listModels,
  probeLLMEndpoint,
  testLLMEndpointInline,
  updateEndpointWritingNotes,
  runDiagnostics,
  getThinkingMode,
  setThinkingMode,
  type LLMEndpointKind,
  type DiagnosticsCheck,
} from '../lib/api';
import {
  listLLMServices,
  getLLMServiceApiKey,
  saveLLMService,
  deleteLLMService,
  type LLMService,
  type ServiceInput,
} from '../lib/api/llmServices';
import { listTaskModels, setTaskModel, type TaskModel } from '../lib/api/taskModels';
import { authStore } from '../lib/auth/authStore';
import './model-settings-modal.css';

const kinds: Record<LLMEndpointKind, string> = { text: '文本', image: '图像', embedding: '向量' };
const blank = (): ServiceInput => ({ name: '', kind: 'text', base_url: '', api_key: '', revision: 0, models: [] });
const draftOf = (s: LLMService): ServiceInput => ({
  name: s.name,
  kind: s.kind,
  base_url: s.base_url,
  api_key: '',
  revision: s.revision,
  models: s.models.map((m) => ({ id: m.id, name: m.name, model: m.model })),
});
const changed = () => window.dispatchEvent(new Event('llm-endpoints-updated'));

interface ConfirmState {
  title: string;
  message: React.ReactNode;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  onConfirm: () => void;
}

export default function ApiKeySettingsModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  return open ? <ServiceManager onClose={onClose} /> : null;
}

function ServiceManager({ onClose }: { onClose: () => void }) {
  const [services, setServices] = useState<LLMService[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [draft, setDraft] = useState<ServiceInput>(blank);
  const [dirty, setDirty] = useState(false);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('model-services-collapsed') === 'true');
  const [tab, setTab] = useState<'config' | 'tasks'>('config');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [results, setResults] = useState<Record<number, string>>({});
  const [probingId, setProbingId] = useState<number | null>(null);
  const [probedCaps, setProbedCaps] = useState<Record<number, Record<string, unknown>>>({});
  const [notesDraft, setNotesDraft] = useState<Record<number, string>>({});
  const [savingNoteId, setSavingNoteId] = useState<number | null>(null);
  const [models, setModels] = useState<string[] | null>(null);
  const [checked, setChecked] = useState<string[]>([]);
  const [modelSearchQuery, setModelSearchQuery] = useState('');
  const [diagnostics, setDiagnostics] = useState<DiagnosticsCheck[] | null>(null);
  const [diagRunning, setDiagRunning] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [revealedKeys, setRevealedKeys] = useState<Record<number, string>>({});
  const [revealing, setRevealing] = useState(false);
  const [confirmDialog, setConfirmDialog] = useState<ConfirmState | null>(null);
  const [keyEdited, setKeyEdited] = useState(false);

  const panel = useRef<HTMLDivElement>(null);
  const epoch = useRef(0);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const taskDirty = useRef(false);
  const selectEscapeEvent = useRef<KeyboardEvent | null>(null);
  const markSelectEscape = (ev?: KeyboardEvent) => {
    selectEscapeEvent.current = ev ?? null;
  };

  const currentService = services.find((s) => s.id === selected);
  const isSavedKey = selected != null && (currentService?.has_api_key ?? true) && !keyEdited;

  const reset = (s?: LLMService) => {
    epoch.current++;
    setSelected(s?.id ?? null);
    setDraft(s ? draftOf(s) : blank());
    setDirty(false);
    setKeyEdited(false);
    setResults({});
    setModels(null);
    setChecked([]);
    setModelSearchQuery('');
    setError('');
    setShowKey(false);
  };

  const checkDiscard = (onProceed: () => void) => {
    if (!dirtyRef.current && !taskDirty.current) {
      onProceed();
      return;
    }
    setConfirmDialog({
      title: '有未保存的修改',
      message: '当前服务配置有未保存的修改，确定要放弃修改吗？',
      confirmText: '确定放弃',
      cancelText: '继续编辑',
      danger: true,
      onConfirm: () => {
        setConfirmDialog(null);
        setDirty(false);
        taskDirty.current = false;
        onProceed();
      },
    });
  };

  const close = () => {
    if (!busyRef.current) checkDiscard(onClose);
  };

  useEffect(() => {
    let live = true;
    listLLMServices()
      .then((data) => {
        if (live) {
          setServices(data);
          reset(data.find((s) => s.kind === 'text') ?? data[0]);
          setLoading(false);
        }
      })
      .catch((e) => {
        if (live) {
          setError(errorMessage(e, '服务加载失败'));
          setLoading(false);
        }
      });
    return () => {
      live = false;
      epoch.current++;
    };
  }, []);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    panel.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (
          e.defaultPrevented
          || document.querySelector('.svc-select-content')
          || selectEscapeEvent.current === e
        ) {
          return;
        }
        e.preventDefault();
        if (confirmDialog) {
          setConfirmDialog(null);
          return;
        }
        if (!busyRef.current) {
          checkDiscard(onClose);
        }
      }
      if (e.key === 'Tab') {
        const nodes = Array.from(
          panel.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled),input:not(:disabled),select:not(:disabled),summary,[tabindex="0"]',
          ) ?? [],
        ).filter((n) => n.getClientRects().length);
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (e.shiftKey && (document.activeElement === first || document.activeElement === panel.current)) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('keydown', key);
      document.body.style.overflow = overflow;
      previous?.focus();
    };
  }, [onClose, confirmDialog]);

  const edit = (patch: Partial<ServiceInput>) => {
    epoch.current++;
    setDraft((d) => ({ ...d, ...patch }));
    setDirty(true);
    setResults({});
    setError('');
  };

  const select = (s?: LLMService) => {
    checkDiscard(() => {
      taskDirty.current = false;
      reset(s);
      setTab('config');
    });
  };

  const persist = async () => {
    setBusy(true);
    setError('');
    try {
      const apiKeyVal = selected == null ? (draft.api_key?.trim() || undefined) : keyEdited ? (draft.api_key?.trim() || undefined) : undefined;
      const saved = await saveLLMService(selected, { ...draft, api_key: apiKeyVal });
      setServices((prev) => (selected == null ? [...prev, saved] : prev.map((s) => (s.id === saved.id ? saved : s))));
      reset(saved);
      changed();
      toast.success('服务与模型已保存');
      try {
        authStore.getState().setUser(await fetchMe());
      } catch {
        toast.error('配置已保存，账号状态刷新失败');
      }
    } catch (e) {
      setError(errorMessage(e, '保存失败，请检查配置'));
    } finally {
      setBusy(false);
    }
  };

  const removeService = () => {
    if (selected == null) return;
    setConfirmDialog({
      title: '删除服务',
      message: `确定要删除服务「${draft.name || '此服务'}」及其下的所有模型吗？使用这些模型的任务将回退到首个可用模型。`,
      confirmText: '确认删除',
      cancelText: '取消',
      danger: true,
      onConfirm: async () => {
        setConfirmDialog(null);
        setBusy(true);
        try {
          await deleteLLMService(selected, draft.revision);
          const data = services.filter((s) => s.id !== selected);
          setServices(data);
          reset(data[0]);
          changed();
          try {
            authStore.getState().setUser(await fetchMe());
          } catch {
            toast.error('服务已删除，账号状态刷新失败');
          }
        } catch (e) {
          setError(errorMessage(e, '删除失败'));
        } finally {
          setBusy(false);
        }
      },
    });
  };

  const toggleShowKey = async () => {
    if (showKey) {
      setShowKey(false);
      return;
    }
    if (keyEdited || selected == null) {
      setShowKey(true);
      return;
    }
    if (revealedKeys[selected]) {
      setShowKey(true);
      return;
    }
    setRevealing(true);
    try {
      const res = await getLLMServiceApiKey(selected);
      if (res.api_key) {
        setRevealedKeys((prev) => ({ ...prev, [selected]: res.api_key }));
      }
      setShowKey(true);
    } catch {
      setShowKey(true);
    } finally {
      setRevealing(false);
    }
  };

  const connection = () => ({
    base_url: draft.base_url.trim(),
    api_key: (selected == null || keyEdited) ? (draft.api_key?.trim() || undefined) : undefined,
    service_id: selected ?? undefined,
    protocol: 'openai' as const,
  });

  const test = async (index: number) => {
    const m = draft.models[index];
    if (!m.model.trim()) {
      setError('请先填写模型 ID');
      return;
    }
    const ticket = epoch.current;
    setBusy(true);
    setResults((r) => ({ ...r, [index]: '测试中…' }));
    try {
      const result = await testLLMEndpointInline({ ...connection(), kind: draft.kind, model: m.model.trim() });
      if (ticket === epoch.current) {
        setResults((r) => ({ ...r, [index]: `${result.ok ? '成功' : '失败'}：${result.message}` }));
      }
    } catch (e) {
      if (ticket === epoch.current) {
        setResults((r) => ({ ...r, [index]: errorMessage(e, '测试失败') }));
      }
    } finally {
      setBusy(false);
    }
  };

  const probe = async (endpointId: number, index: number) => {
    const ticket = epoch.current;
    setProbingId(endpointId);
    setResults((r) => ({ ...r, [index]: '探测中…' }));
    try {
      const res = await probeLLMEndpoint(endpointId);
      if (ticket !== epoch.current) return;
      const caps = (res.capabilities || {}) as Record<string, unknown>;
      setProbedCaps((prev) => ({ ...prev, [endpointId]: caps }));
      setServices((prev) => prev.map((s) => ({
        ...s,
        models: s.models.map((mod) => (
          mod.id === endpointId ? { ...mod, capabilities: { ...(mod.capabilities || {}), ...caps } } : mod
        )),
      })));
      const statusText = caps.probe_status === 'ok' ? '探测正常' : caps.probe_status === 'degraded' ? '部分探测' : '探测完成';
      setResults((r) => ({ ...r, [index]: res.ok ? `成功：${statusText}` : '失败：探测未完成' }));
      toast.success(res.ok ? `能力探测完成：${res.model}` : `探测未完成：${res.model}`);
    } catch (e) {
      if (ticket === epoch.current) {
        setResults((r) => ({ ...r, [index]: errorMessage(e, '探测失败') }));
      }
    } finally {
      if (ticket === epoch.current) setProbingId(null);
    }
  };

  const saveWritingNotes = async (endpointId: number, rawValue: string) => {
    const trimmed = rawValue.trim().slice(0, 300);
    setSavingNoteId(endpointId);
    try {
      const updated = await updateEndpointWritingNotes(endpointId, trimmed);
      const nextCaps = (updated.capabilities || {}) as Record<string, unknown>;
      setProbedCaps((prev) => ({ ...prev, [endpointId]: nextCaps }));
      setServices((prev) => prev.map((s) => ({
        ...s,
        models: s.models.map((mod) => (mod.id === endpointId ? { ...mod, capabilities: nextCaps } : mod)),
      })));
      toast.success(trimmed ? '已保存该模型写作避坑备忘' : '已清空该模型写作避坑备忘');
    } catch (e) {
      toast.error(errorMessage(e, '保存避坑备忘失败'));
    } finally {
      setSavingNoteId(null);
    }
  };

  const renderCapBadges = (endpointId?: number) => {
    if (!endpointId) return null;
    const savedModel = currentService?.models.find((mod) => mod.id === endpointId);
    const caps = probedCaps[endpointId] || (savedModel?.capabilities as Record<string, unknown> | null);
    const currentNote = notesDraft[endpointId] ?? String(caps?.writing_notes ?? '');
    const pills: { label: string; tone: 'ok' | 'warn' | 'muted' }[] = [];
    if (caps?.probe_status === 'ok') pills.push({ label: '探测正常', tone: 'ok' });
    else if (caps?.probe_status === 'degraded') pills.push({ label: '部分探测', tone: 'warn' });
    else if (caps?.probe_status === 'failed') pills.push({ label: '探测失败', tone: 'warn' });
    if (typeof caps?.baseline_latency_ms === 'number' && caps.baseline_latency_ms > 0) {
      pills.push({ label: `${(caps.baseline_latency_ms / 1000).toFixed(1)}s`, tone: 'muted' });
    }
    if (caps?.reasoning_effort_supported === true) pills.push({ label: 'low思考', tone: 'ok' });
    if (caps?.reasoning_budget_supported === true) pills.push({ label: '预算思考', tone: 'muted' });
    if (caps?.disable_thinking === true) pills.push({ label: '可关思考', tone: 'muted' });
    return (
      <div className="flex items-center gap-3">
        {pills.length > 0 && (
          <div className="flex flex-wrap gap-1" aria-label="模型推理能力">
            {pills.map((p) => (
              <span
                key={p.label}
                className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium border ${
                  p.tone === 'ok'
                    ? 'bg-emerald-50 text-emerald-700 border-emerald-200/70'
                    : p.tone === 'warn'
                      ? 'bg-amber-50 text-amber-700 border-amber-200/70'
                      : 'bg-stone-100 text-[#6b6557] border-stone-200/70'
                }`}
              >
                {p.label}
              </span>
            ))}
          </div>
        )}
        <input
          type="text"
          maxLength={300}
          aria-label="模型写作避坑备忘"
          value={currentNote}
          disabled={savingNoteId === endpointId}
          onChange={(e) => setNotesDraft((prev) => ({ ...prev, [endpointId]: e.target.value }))}
          onBlur={() => {
            const persisted = String(caps?.writing_notes ?? '');
            if (currentNote.trim() !== persisted.trim()) {
              void saveWritingNotes(endpointId, currentNote);
            }
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.currentTarget.blur();
            }
          }}
          placeholder="避坑备忘（如：易超字数、爱用硬币比喻）"
          className="w-full min-w-[150px] rounded border border-stone-200 bg-stone-50/70 px-1.5 py-0.5 text-[10.5px] text-[#3d3930] outline-none focus:border-[#725039]"
        />
      </div>
    );
  };

  const fetchModels = async () => {
    setBusy(true);
    setError('');
    try {
      const r = await listModels(connection());
      if (!r.ok) {
        setError(r.message || '获取失败，可手动添加模型');
        return;
      }
      setModels(r.models ?? []);
      setChecked([]);
      setModelSearchQuery('');
    } catch (e) {
      setError(errorMessage(e, '获取模型失败'));
    } finally {
      setBusy(false);
    }
  };

  const importModels = () => {
    const newModels = checked
      .filter((id) => !draft.models.some((m) => m.model === id))
      .map((model) => {
        const shortName = model.includes('/') ? model.split('/').pop()! : model;
        return { name: shortName.slice(0, 60), model };
      });
    edit({ models: [...draft.models, ...newModels] });
    setModels(null);
    toast.success(`已添加 ${newModels.length} 个模型`);
  };

  const runDiag = async () => {
    setDiagRunning(true);
    try {
      const res = await runDiagnostics();
      setDiagnostics(res.checks);
    } catch (e) {
      setError(errorMessage(e, '诊断失败'));
    } finally {
      setDiagRunning(false);
    }
  };

  const filteredModels = useMemo(() => {
    if (!models) return [];
    if (!modelSearchQuery.trim()) return models;
    const q = modelSearchQuery.trim().toLowerCase();
    return models.filter((m) => m.toLowerCase().includes(q));
  }, [models, modelSearchQuery]);

  const toggleSelectAll = () => {
    const allFiltered = filteredModels;
    const allSelected = allFiltered.every((m) => checked.includes(m));
    if (allSelected) {
      setChecked((prev) => prev.filter((id) => !allFiltered.includes(id)));
    } else {
      setChecked((prev) => Array.from(new Set([...prev, ...allFiltered])));
    }
  };

  const renderResult = (res?: string) => {
    if (!res) {
      return <span className="inline-flex items-center text-[11px] text-[#6b6557] bg-stone-100 px-2 py-0.5 rounded">未测试</span>;
    }
    if (res === '测试中…') {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] text-amber-700 bg-amber-50 border border-amber-200/60 px-2 py-0.5 rounded font-medium">
          <Loader2 size={11} className="animate-spin text-amber-600" />
          测试中…
        </span>
      );
    }
    if (res.startsWith('成功')) {
      return (
        <span className="inline-flex items-center gap-1 text-[11px] text-emerald-700 bg-emerald-50 border border-emerald-200/60 px-2 py-0.5 rounded font-medium" title={res}>
          <Check size={11} className="text-emerald-600" />
          {res}
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 text-[11px] text-red-700 bg-red-50 border border-red-200/60 px-2 py-0.5 rounded font-medium" title={res}>
        <X size={11} className="text-red-500" />
        {res}
      </span>
    );
  };

  const allText = services.filter((s) => s.kind === 'text').flatMap((s) => s.models.map((m) => ({ ...m, service_name: s.name })));

  return (
    <div
      className="svc-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div className="svc-modal" role="dialog" aria-modal="true" aria-labelledby="svc-title" ref={panel} tabIndex={-1}>
        <header className="svc-header">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 border border-emerald-100/60 shadow-xs flex items-center justify-center shrink-0">
              <KeyRound size={16} />
            </div>
            <div>
              <h2 id="svc-title">模型设置</h2>
              <p>连接服务商 API，管理旗下模型并按需分配到创作任务。</p>
            </div>
          </div>
          <div className="svc-actions">
            <button
              type="button"
              disabled={busy || diagRunning}
              onClick={() => {
                if (diagnostics) setDiagnostics(null);
                else void runDiag();
              }}
              title="运行网络连通性与底层系统诊断"
              className={diagnostics ? 'svc-btn-active' : ''}
            >
              {diagRunning ? (
                <Loader2 size={13} className="animate-spin text-emerald-600" />
              ) : (
                <Activity size={13} className="text-stone-500" />
              )}
              <span>系统诊断</span>
            </button>
            <button className="svc-icon" aria-label="关闭模型管理" disabled={busy} onClick={close}>
              <X size={18} />
            </button>
          </div>
        </header>

        {/* ── 系统诊断浮窗（独立气泡，不挤压主布局） ── */}
        {diagnostics && (
          <div className="svc-diagnostics-popover animate-in fade-in zoom-in-95 duration-150">
            <div className="svc-diag-head">
              <div className="flex items-center gap-1.5 font-semibold text-xs text-[#342f29]">
                <Activity size={14} className="text-[#725039]" />
                <span>系统连通性与服务诊断</span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={diagRunning}
                  onClick={runDiag}
                  className="svc-icon"
                  title="重新诊断"
                >
                  <RefreshCw size={13} className={diagRunning ? 'animate-spin' : ''} />
                </button>
                <button
                  type="button"
                  onClick={() => setDiagnostics(null)}
                  className="svc-icon"
                  title="关闭诊断浮窗"
                >
                  <X size={13} />
                </button>
              </div>
            </div>
            <div className="svc-diag-body">
              {diagRunning ? (
                <div className="py-6 flex flex-col items-center justify-center text-xs text-[#8a7f72] gap-2">
                  <Loader2 size={18} className="animate-spin text-[#725039]" />
                  <span>正在检测服务连通性与响应…</span>
                </div>
              ) : (
                diagnostics.map((d) => (
                  <div key={d.name} className={`svc-diag-item ${d.ok ? 'ok' : 'fail'}`}>
                    {d.ok ? (
                      <CheckCircle2 size={14} className="text-[#257857] shrink-0 mt-0.5" />
                    ) : (
                      <XCircle size={14} className="text-[#b42318] shrink-0 mt-0.5" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-1 mb-0.5">
                        <span className="font-semibold text-xs">{d.name}</span>
                        <span className="text-[11px] font-mono opacity-80">{d.latency_ms}ms</span>
                      </div>
                      <p className="text-[11px] opacity-90 break-all">{d.detail}</p>
                    </div>
                  </div>
                ))
              )}
            </div>
            <div className="svc-diag-foot">
              <span>实时检测模型端点、向量检索与分析引擎</span>
              <button type="button" onClick={() => setDiagnostics(null)} className="text-[#725039] hover:underline font-medium">
                收起浮窗
              </button>
            </div>
          </div>
        )}

        <div className="svc-body">
          {/* ── 左侧服务列表 ── */}
          <aside className={`svc-side ${collapsed ? 'collapsed' : ''}`}>
            <div className="svc-side-head">
              {!collapsed && <span>服务配置</span>}
              <button
                className="svc-icon"
                aria-label={collapsed ? '展开服务侧栏' : '收起服务侧栏'}
                aria-expanded={!collapsed}
                onClick={() => {
                  setCollapsed(!collapsed);
                  localStorage.setItem('model-services-collapsed', String(!collapsed));
                }}
              >
                {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
              </button>
            </div>
            {!collapsed && (
              <div className="svc-service-list">
                {(Object.keys(kinds) as LLMEndpointKind[]).map((kind) => (
                  <section key={kind}>
                    <h4>{kinds[kind]}服务</h4>
                    {services
                      .filter((s) => s.kind === kind)
                      .map((s) => (
                        <button
                          disabled={busy}
                          className={`svc-service ${s.id === selected ? 'selected' : ''}`}
                          key={s.id}
                          onClick={() => select(s)}
                        >
                          <strong>{s.name}</strong>
                          <small>
                            {s.models.length} 个模型 · {kinds[kind]}
                          </small>
                        </button>
                      ))}
                    {!services.some((s) => s.kind === kind) && <p className="svc-empty">尚未配置</p>}
                  </section>
                ))}
                <button className="svc-add" disabled={busy || loading} onClick={() => select()}>
                  <Plus size={14} /> 添加服务
                </button>
              </div>
            )}
          </aside>

          {/* ── 右侧工作区 ── */}
          <section className="svc-workspace">
            <nav className="svc-tabs">
              {(['config', 'tasks'] as const).map((t) => (
                <button
                  disabled={busy}
                  key={t}
                  className={tab === t ? 'selected' : ''}
                  onClick={() => {
                    checkDiscard(() => {
                      taskDirty.current = false;
                      reset(services.find((s) => s.id === selected));
                      setTab(t);
                    });
                  }}
                >
                  {t === 'config' ? '服务与模型' : '任务与偏好'}
                </button>
              ))}
            </nav>

            {tab === 'tasks' ? (
              <TaskAssignments
                endpoints={allText}
                onSelectEscape={markSelectEscape}
                onDirty={(v) => {
                  taskDirty.current = v;
                }}
              />
            ) : (
              <div className="svc-editor">
                {loading ? (
                  <div className="py-12 flex items-center justify-center text-xs text-[#8a7f72] gap-2">
                    <Loader2 size={16} className="animate-spin text-[#725039]" />
                    <span>正在加载服务配置…</span>
                  </div>
                ) : (
                  <fieldset disabled={busy}>
                    <div className="svc-heading">
                      <h3>{selected == null ? '添加服务' : services.find((s) => s.id === selected)?.name}</h3>
                      <small>{kinds[draft.kind]}服务 · OpenAI 兼容</small>
                    </div>

                    <div className="svc-fields">
                      <label>
                        <span>服务名称</span>
                        <input
                          maxLength={60}
                          value={draft.name}
                          onChange={(e) => edit({ name: e.target.value })}
                          placeholder="例如：火山方舟"
                        />
                      </label>
                      <div className="svc-field">
                        <span className="svc-field-label" id="svc-kind-label">服务类型</span>
                        <SvcSelect
                          ariaLabel="服务类型"
                          ariaLabelledBy="svc-kind-label"
                          value={draft.kind}
                          disabled={selected != null || busy}
                          onEscapeClose={markSelectEscape}
                          onValueChange={(v) => edit({ kind: v as LLMEndpointKind, models: [] })}
                          options={Object.entries(kinds).map(([k, v]) => ({ value: k, label: v }))}
                        />
                      </div>
                      <label className="wide">
                        <span>服务地址 · Base URL</span>
                        <input
                          value={draft.base_url}
                          onChange={(e) => {
                            edit({ base_url: e.target.value });
                            setModels(null);
                          }}
                          placeholder="https://api.example.com/v1"
                        />
                      </label>

                      {/* ── API Key (完全贴合图3：简洁标签 + 满行密文圆点 + 右侧眼睛图标) ── */}
                      <label className="wide">
                        <span>API Key</span>
                        <div className="svc-input-wrap">
                          <input
                            type={showKey ? 'text' : 'password'}
                            autoComplete="off"
                            value={
                              isSavedKey
                                ? showKey
                                  ? (revealedKeys[selected!] || currentService?.models.find((m) => m.api_key_masked)?.api_key_masked || 'sk-••••••••••••••••••••••••')
                                  : '•'.repeat(88)
                                : draft.api_key ?? ''
                            }
                            onFocus={(e) => {
                              if (isSavedKey && !showKey) e.target.select();
                            }}
                            onKeyDown={(e) => {
                              if (isSavedKey && !showKey && (e.key === 'Backspace' || e.key === 'Delete')) {
                                e.preventDefault();
                                setKeyEdited(true);
                                edit({ api_key: '' });
                              }
                            }}
                            onChange={(e) => {
                              setKeyEdited(true);
                              let val = e.target.value;
                              if (!showKey) {
                                val = val.replace(/•/g, '');
                              }
                              edit({ api_key: val });
                            }}
                            placeholder={
                              selected == null
                                ? '由此服务下的所有模型共用；本机可填 ollama'
                                : '已保存 · 留空保持不变'
                            }
                            className={`font-mono text-xs ${isSavedKey && !showKey ? 'svc-key-masked' : ''}`}
                          />
                          <button
                            type="button"
                            tabIndex={-1}
                            disabled={revealing}
                            onClick={toggleShowKey}
                            className="svc-eye-btn"
                            title={showKey ? '隐藏密钥' : '显示密钥'}
                            aria-label={showKey ? '隐藏密钥' : '显示密钥'}
                          >
                            {revealing ? (
                              <Loader2 size={16} className="animate-spin text-[#8a7f72]" />
                            ) : showKey ? (
                              <EyeOff size={16} strokeWidth={1.6} />
                            ) : (
                              <Eye size={16} strokeWidth={1.6} />
                            )}
                          </button>
                        </div>
                      </label>
                    </div>

                    {/* ── 模型映射区域 ── */}
                    <div className="svc-model-head">
                      <div>
                        <h4>
                          模型映射 <small>{draft.models.length}</small>
                        </h4>
                        <p>共用上方接口地址与 API Key。新增模型可直接在写作对话与各项任务中选用。</p>
                      </div>
                      <div className="svc-actions">
                        <button type="button" onClick={fetchModels} disabled={busy} title="从服务商接口拉取模型列表">
                          <Download size={13} className="text-stone-500" />
                          <span>获取模型列表</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => edit({ models: [...draft.models, { name: '', model: '' }] })}
                          title="手动添加一行模型"
                        >
                          <Plus size={13} className="text-stone-500" />
                          <span>添加模型</span>
                        </button>
                      </div>
                    </div>

                    <table className="svc-model-table">
                      <thead>
                        <tr>
                          <th>显示名称</th>
                          <th>模型 ID</th>
                          <th>连接状态</th>
                          <th className="text-right">操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {draft.models.map((m, i) => (
                          <Fragment key={m.id ?? `new-${i}`}>
                          <tr>
                            <td>
                              <input
                                aria-label="模型显示名称"
                                maxLength={60}
                                value={m.name}
                                placeholder="例如：DeepSeek V3"
                                onChange={(e) =>
                                  edit({
                                    models: draft.models.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)),
                                  })
                                }
                              />
                            </td>
                            <td>
                              <input
                                aria-label="模型 ID"
                                className="svc-model-id"
                                maxLength={120}
                                value={m.model}
                                placeholder="例如：deepseek-chat"
                                onChange={(e) =>
                                  edit({
                                    models: draft.models.map((x, j) => (j === i ? { ...x, model: e.target.value } : x)),
                                  })
                                }
                              />
                            </td>
                            <td className="svc-result" role="status">
                              <div>{renderResult(results[i])}</div>
                            </td>
                            <td className="text-right">
                              <div className="flex items-center justify-end gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => test(i)}
                                  disabled={busy}
                                  title={draft.kind === 'image' ? '实际生成一张图，会消耗额度' : '测试该模型连通性'}
                                >
                                  <Zap size={11} className="text-stone-500" />
                                  <span>{draft.kind === 'image' ? '测试生图' : '测试'}</span>
                                </button>
                                {draft.kind === 'text' && m.id && (
                                  <button
                                    type="button"
                                    onClick={() => void probe(m.id!, i)}
                                    disabled={busy || probingId === m.id}
                                    title="探测思考/推理能力与基线延迟"
                                  >
                                    {probingId === m.id ? (
                                      <Loader2 size={11} className="animate-spin text-stone-500" />
                                    ) : (
                                      <Gauge size={11} className="text-stone-500" />
                                    )}
                                    <span>探测</span>
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="svc-remove"
                                  aria-label={`移除模型 ${m.name || i + 1}`}
                                  onClick={() => {
                                    if (m.id) {
                                      setConfirmDialog({
                                        title: '移除模型',
                                        message: `确定要从该服务移除模型「${m.name || m.model || i + 1}」吗？保存配置后生效，已有任务绑定将回退到首个模型。`,
                                        confirmText: '确认移除',
                                        cancelText: '取消',
                                        danger: true,
                                        onConfirm: () => {
                                          setConfirmDialog(null);
                                          edit({ models: draft.models.filter((_, j) => j !== i) });
                                        },
                                      });
                                    } else {
                                      edit({ models: draft.models.filter((_, j) => j !== i) });
                                    }
                                  }}
                                  title="从该服务中移除此模型"
                                >
                                  <Trash2 size={11} />
                                  <span>移除</span>
                                </button>
                              </div>
                            </td>
                          </tr>
                          {draft.kind === 'text' && m.id && (
                            <tr><td colSpan={4}>{renderCapBadges(m.id)}</td></tr>
                          )}
                          </Fragment>
                        ))}
                      </tbody>
                    </table>
                    {!draft.models.length && <p className="svc-empty">添加模型 ID 后，即可在对话或任务中选择它。</p>}
                  </fieldset>
                )}
              </div>
            )}
          </section>
        </div>

        {error && (
          <p className="svc-error" role="alert">
            {error}
          </p>
        )}

        {tab === 'config' && (
          <footer className="svc-footer">
            <small>
              {dirty ? (
                <span className="flex items-center gap-1.5 text-amber-700 font-medium">
                  <span className="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse" />
                  有未保存的修改
                </span>
              ) : (
                '每种类型首次使用第一个模型；手动选择后独立记住。'
              )}
            </small>
            {selected != null && (
              <button type="button" className="svc-remove" disabled={busy} onClick={removeService}>
                <Trash2 size={14} /> 删除服务
              </button>
            )}
            <button type="button" disabled={busy} onClick={close}>
              关闭
            </button>
            <button type="button" className="svc-primary" disabled={busy || loading || !dirty} onClick={persist}>
              {busy && <Loader2 size={14} className="animate-spin" />}
              <span>保存配置</span>
            </button>
          </footer>
        )}

        {/* ── 多选获取模型弹窗 (浮动层) ── */}
        {models && (
          <div className="svc-dialog-overlay" onMouseDown={() => setModels(null)}>
            <div className="svc-dialog-box animate-in fade-in zoom-in-95 duration-150" onMouseDown={(e) => e.stopPropagation()}>
              <div className="svc-dialog-header">
                <div>
                  <h3>从服务商获取模型列表（可多选）</h3>
                  <p>共获取到 {models.length} 个可用模型，请勾选需要添加到此服务的模型</p>
                </div>
                <button type="button" className="svc-icon" onClick={() => setModels(null)}>
                  <X size={16} />
                </button>
              </div>

              <div className="svc-dialog-body">
                {/* 搜索与全选工具栏 */}
                <div className="svc-dialog-toolbar">
                  <div className="svc-search-wrap">
                    <Search size={14} className="text-stone-400" />
                    <input
                      value={modelSearchQuery}
                      onChange={(e) => setModelSearchQuery(e.target.value)}
                      placeholder="搜索模型关键字（如 deepseek, qwen, flash...）"
                    />
                  </div>
                  <button type="button" onClick={toggleSelectAll} className="svc-btn-sm">
                    {filteredModels.every((m) => checked.includes(m)) && filteredModels.length > 0
                      ? '取消全选'
                      : `全选 (${filteredModels.length})`}
                  </button>
                  {checked.length > 0 && (
                    <button type="button" onClick={() => setChecked([])} className="svc-btn-text">
                      清空
                    </button>
                  )}
                </div>

                {/* 模型列表 */}
                <div className="svc-dialog-list">
                  {filteredModels.length === 0 ? (
                    <p className="svc-empty text-center py-6">未匹配到相关模型</p>
                  ) : (
                    filteredModels.map((id) => {
                      const isAdded = draft.models.some((m) => m.model === id);
                      const isChecked = checked.includes(id);

                      return (
                        <label key={id} className={`svc-dialog-item ${isChecked ? 'checked' : ''}`}>
                          <input
                            type="checkbox"
                            checked={isChecked}
                            disabled={isAdded}
                            onChange={(e) =>
                              setChecked((c) => (e.target.checked ? [...c, id] : c.filter((x) => x !== id)))
                            }
                          />
                          <span className="svc-model-name font-mono">{id}</span>
                          {isAdded && <span className="svc-badge-added">已在列表中</span>}
                        </label>
                      );
                    })
                  )}
                </div>
              </div>

              <div className="svc-dialog-footer">
                <span>
                  已勾选 <strong>{checked.length}</strong> 个模型
                </span>
                <div className="svc-actions">
                  <button type="button" onClick={() => setModels(null)}>
                    取消
                  </button>
                  <button type="button" className="svc-primary" onClick={importModels} disabled={!checked.length}>
                    添加选中的 {checked.length} 个模型
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ── 自定义确认提示弹窗 (纸感典雅风，替代原生 window.confirm) ── */}
        {confirmDialog && (
          <div className="svc-confirm-overlay" role="dialog" aria-modal="true" onMouseDown={() => setConfirmDialog(null)}>
            <div className="svc-confirm-box animate-in fade-in zoom-in-95 duration-150" onMouseDown={(e) => e.stopPropagation()}>
              <div className="svc-confirm-body">
                <div className={`svc-confirm-icon ${confirmDialog.danger ? 'danger' : 'warning'}`}>
                  <AlertTriangle size={20} />
                </div>
                <div className="svc-confirm-content">
                  <h3>{confirmDialog.title}</h3>
                  <p>{confirmDialog.message}</p>
                </div>
              </div>
              <div className="svc-confirm-foot">
                <button
                  type="button"
                  onClick={() => setConfirmDialog(null)}
                >
                  {confirmDialog.cancelText || '取消'}
                </button>
                <button
                  type="button"
                  className={confirmDialog.danger ? 'btn-danger' : 'btn-confirm'}
                  onClick={() => confirmDialog.onConfirm()}
                >
                  {confirmDialog.confirmText || '确定'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

interface SelectOption {
  value: string;
  label: string;
}

function SvcSelect({
  id,
  ariaLabel,
  ariaLabelledBy,
  value,
  placeholder = '请选择',
  disabled = false,
  options,
  onValueChange,
  onEscapeClose,
}: {
  id?: string;
  ariaLabel?: string;
  ariaLabelledBy?: string;
  value: string;
  placeholder?: string;
  disabled?: boolean;
  options: SelectOption[];
  onValueChange: (next: string) => void;
  onEscapeClose?: (ev?: KeyboardEvent) => void;
}) {
  return (
    <Select.Root value={value || undefined} disabled={disabled} onValueChange={onValueChange}>
      <Select.Trigger
        id={id}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        className="svc-select-trigger"
      >
        <span className="svc-select-value">
          <Select.Value placeholder={placeholder} />
        </span>
        <Select.Icon className="svc-select-icon">
          <ChevronDown size={14} strokeWidth={1.8} />
        </Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Content
          className="svc-select-content"
          position="popper"
          sideOffset={6}
          align="start"
          onEscapeKeyDown={(ev) => onEscapeClose?.(ev)}
        >
          <Select.Viewport className="svc-select-viewport">
            {options.map((opt) => (
              <Select.Item key={opt.value} value={opt.value} className="svc-select-item">
                <Select.ItemText>{opt.label}</Select.ItemText>
                <Select.ItemIndicator className="svc-select-check">
                  <Check size={13} strokeWidth={2.2} />
                </Select.ItemIndicator>
              </Select.Item>
            ))}
          </Select.Viewport>
        </Select.Content>
      </Select.Portal>
    </Select.Root>
  );
}

const THINKING_OPTIONS: Array<{ value: number; title: string; hint: string }> = [
  { value: 0, title: '关闭', hint: '速度最快' },
  { value: 2048, title: '均衡', hint: '默认推荐' },
  { value: 4096, title: '深度思考', hint: '复杂规划' },
  { value: 8192, title: '最强推理', hint: '耗时较长' },
];

function ThinkingPreferenceSection() {
  const [value, setValue] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getThinkingMode()
      .then((r) => setValue(r.budget))
      .catch(() => {});
  }, []);

  const choose = async (next: number) => {
    if (saving || value === next) return;
    const prev = value;
    setValue(next);
    setSaving(true);
    try {
      await setThinkingMode(next);
      toast.success('思考偏好已保存');
    } catch {
      setValue(prev);
      toast.error('思考偏好保存失败');
    } finally {
      setSaving(false);
    }
  };

  const isCustomBudget = value !== null && !THINKING_OPTIONS.some((o) => o.value === value);

  return (
    <section className="svc-think-section" aria-labelledby="svc-think-title">
      <div className="svc-heading svc-think-head">
        <div>
          <div className="svc-think-title-row">
            <h3 id="svc-think-title">全局思考偏好（旧版开关）</h3>
            <span className="svc-think-live">切换即生效</span>
          </div>
          <p>仅用于旧版对话编排（0=关闭，&gt;0=开启）；各阶段具体思考强度（关/低/中/高）请在上方任务列表按槽位选择。</p>
        </div>
      </div>

      <div className="svc-think-grid" role="radiogroup" aria-label="思考偏好">
        {THINKING_OPTIONS.map((opt) => {
          const active = value === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={active}
              disabled={saving}
              onClick={() => void choose(opt.value)}
              className={`svc-think-opt ${active ? 'active' : ''}`}
            >
              <span className="svc-think-opt-top">
                <span className="svc-think-opt-title">{opt.title}</span>
                {active && <Check size={13} strokeWidth={2.3} className="svc-think-opt-check" />}
              </span>
              <span className="svc-think-opt-hint">{opt.hint}</span>
            </button>
          );
        })}
      </div>

      {isCustomBudget && (
        <p className="svc-think-custom">当前为自定义预算（{value} tokens），点击上方任一档位可切换。</p>
      )}
    </section>
  );
}

function TaskAssignments({
  endpoints,
  onDirty,
  onSelectEscape,
}: {
  endpoints: LLMService['models'];
  onDirty: (v: boolean) => void;
  onSelectEscape?: (ev?: KeyboardEvent) => void;
}) {
  const baseId = useId();
  const [rows, setRows] = useState<TaskModel[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let live = true;
    listTaskModels()
      .then((r) => {
        if (live) {
          setRows(r.map((t) => ({ ...t, endpoint_id: t.endpoint_id ?? endpoints[0]?.id ?? null })));
          setLoading(false);
        }
      })
      .catch((e) => {
        if (live) {
          setError(errorMessage(e, '任务配置加载失败'));
          setLoading(false);
        }
      });
    return () => {
      live = false;
    };
  }, [endpoints.length]);

  const save = async () => {
    setSaving(true);
    setError('');
    try {
      for (const row of rows) {
        await setTaskModel(row.task, row.endpoint_id, row.reasoning_effort ?? null);
      }
      onDirty(false);
      changed();
      toast.success('任务分配已保存');
    } catch (e) {
      setError(errorMessage(e, '部分任务可能已保存，请重试'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="svc-editor">
        <div className="svc-heading">
          <div>
            <h3>任务使用的模型</h3>
            <p>分别选择各创作阶段使用的文本模型，互不影响；默认跟随首个模型。</p>
          </div>
        </div>
        {loading ? (
          <div className="py-12 flex items-center justify-center text-xs text-[#8a7f72] gap-2">
            <Loader2 size={16} className="animate-spin text-[#725039]" />
            <span>正在加载任务配置…</span>
          </div>
        ) : (
          <div className="svc-task-list">
            {rows.map((row) => {
              const triggerId = `${baseId}-task-${row.task}`;
              const hasOrphan = row.endpoint_id != null && !endpoints.some((e) => e.id === row.endpoint_id);
              const options: SelectOption[] = [
                ...(hasOrphan
                  ? [{ value: String(row.endpoint_id), label: '原模型已不可用，请重新选择' }]
                  : []),
                ...endpoints.map((e) => {
                  const prefix =
                    e.service_name && e.service_name !== e.name
                      ? `${e.service_name} / ${e.name}`
                      : e.name || e.service_name;
                  return {
                    value: String(e.id),
                    label: `${prefix} · ${e.model}`,
                  };
                }),
              ];
              const effortId = `${baseId}-effort-${row.task}`;
              const effortOptions: SelectOption[] = [
                { value: 'auto', label: '自动' },
                { value: 'off', label: '关' },
                { value: 'low', label: '低' },
                { value: 'medium', label: '中' },
                { value: 'high', label: '高' },
              ];
              return (
                <div className="svc-task-row" key={row.task}>
                  <label htmlFor={triggerId}>{row.label}</label>
                  <div className="flex items-center gap-2 min-w-0 flex-1">
                    <div className="min-w-0 flex-1">
                      <SvcSelect
                        id={triggerId}
                        ariaLabel={row.label}
                        disabled={saving || !endpoints.length}
                        placeholder="请先添加模型"
                        value={row.endpoint_id != null ? String(row.endpoint_id) : ''}
                        options={options}
                        onEscapeClose={onSelectEscape}
                        onValueChange={(v) => {
                          setRows((r) =>
                            r.map((t) => (t.task === row.task ? { ...t, endpoint_id: Number(v) } : t)),
                          );
                          onDirty(true);
                        }}
                      />
                    </div>
                    <div className="w-[82px] shrink-0">
                      <SvcSelect
                        id={effortId}
                        ariaLabel={`${row.label}思考强度`}
                        disabled={saving || !endpoints.length}
                        placeholder="自动"
                        value={row.reasoning_effort ?? 'auto'}
                        options={effortOptions}
                        onEscapeClose={onSelectEscape}
                        onValueChange={(v) => {
                          const next = v === 'auto' ? null : (v as 'off' | 'low' | 'medium' | 'high');
                          setRows((r) =>
                            r.map((t) => (t.task === row.task ? { ...t, reasoning_effort: next } : t)),
                          );
                          onDirty(true);
                        }}
                      />
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        {error && (
          <p className="svc-error" role="alert">
            {error}
          </p>
        )}

        <ThinkingPreferenceSection />
      </div>
      <footer className="svc-footer">
        <small>切换对话模型不会更改这些任务的选择。</small>
        <button className="svc-primary" disabled={loading || saving || !endpoints.length} onClick={save}>
          {saving && <Loader2 size={13} className="animate-spin" />}
          <span>保存任务分配</span>
        </button>
      </footer>
    </>
  );
}
