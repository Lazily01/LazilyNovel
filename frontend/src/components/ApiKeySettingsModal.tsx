/**
 * API Key / LLM 端点设置弹窗（多端点版）。
 *
 * 左侧：用户已添加的端点列表（按 kind 分组：文本 / 图像）
 * 右侧：编辑表单
 *   - 顶部：模板按钮（DeepSeek / 通义千问 / 火山豆包 / Kimi / Ollama 本机 / 自定义）
 *           点击后预填 base_url + 模型名占位，用户只需贴 key
 *   - 表单：名称、Base URL、Model、API Key（只能输入新值或留空）
 *   - 底部：测试连接、保存、删除
 *
 * 数据流：操作直接打到 /api/users/me/llm-endpoints/*；保存/激活后刷新本地列表 +
 * 同步 authStore.user 的 has_active_*_endpoint 字段（让 WritePage 即时拿到）。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../lib/errors';
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Plus,
  RefreshCw,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import {
  activateLLMEndpoint,
  createLLMEndpoint,
  deleteLLMEndpoint,
  fetchMe,
  getThinkingMode,
  listLLMEndpoints,
  listModels,
  patchLLMEndpoint,
  setThinkingMode,
  testLLMEndpoint,
  runDiagnostics,
  type LLMEndpoint,
  type LLMEndpointKind,
  type LLMProtocol,
  type LLMTestResult,
  type DiagnosticsCheck,
  probeLLMEndpoint,
} from '../lib/api';
import { listTaskModels, setTaskModel, type TaskModel } from '../lib/api/taskModels';
import { authStore } from '../lib/auth/authStore';

interface Props {
  open: boolean;
  onClose: () => void;
}

// ─── 模板：常见 LLM 服务的预设 ─────────────
interface ServiceTemplate {
  id: string;
  label: string;
  kind: LLMEndpointKind;
  base_url: string;
  model: string;
  hint?: string;
  protocol?: LLMProtocol;
}

const TEMPLATES: ServiceTemplate[] = [
  // ── 文本模型 ──
  { id: 'deepseek', label: 'DeepSeek', kind: 'text', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
  { id: 'qwen', label: '通义千问', kind: 'text', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  { id: 'doubao', label: '火山豆包', kind: 'text', base_url: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-seed-1-6-250615', hint: '在火山方舟控制台获取 Endpoint ID 作为 model 名' },
  { id: 'zhipu', label: '智谱清言', kind: 'text', base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-plus' },
  { id: 'kimi', label: 'Kimi (月之暗面)', kind: 'text', base_url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
  { id: 'siliconflow', label: '硅基流动', kind: 'text', base_url: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3' },
  { id: 'baidu', label: '百度千帆', kind: 'text', base_url: 'https://qianfan.baidubce.com/v2', model: 'ernie-4.0-turbo-128k' },
  { id: 'hunyuan', label: '腾讯混元', kind: 'text', base_url: 'https://api.hunyuan.cloud.tencent.com/v1', model: 'hunyuan-turbos-latest' },
  { id: 'ollama', label: 'Ollama 本机', kind: 'text', base_url: 'http://localhost:11434/v1', model: 'qwen2.5:7b', hint: '本机模型不需要真 API Key，填 "ollama" 即可' },
  { id: 'anthropic', label: 'Anthropic Claude', kind: 'text', base_url: 'https://api.anthropic.com', model: 'claude-sonnet-4-20250514', protocol: 'anthropic', hint: '原生 Anthropic 协议，无需中转代理。API Key 以 sk-ant- 开头' },
  { id: 'custom', label: '自定义文本', kind: 'text', base_url: '', model: '' },
  // ── 图像模型 ──
  { id: 'image-duojie', label: 'Duojie 图像', kind: 'image', base_url: 'https://api.duojie.games/v1', model: 'gpt-image-2' },
  { id: 'image-siliconflow', label: '硅基流动 FLUX', kind: 'image', base_url: 'https://api.siliconflow.cn/v1', model: 'black-forest-labs/FLUX.1-dev' },
  { id: 'image-qwen', label: '通义万相', kind: 'image', base_url: 'https://dashscope.aliyuncs.com/api/v1', model: 'wan2.1-t2i-turbo' },
  { id: 'image-custom', label: '自定义图像', kind: 'image', base_url: '', model: '' },
  // ── Embedding 模型 ──
  { id: 'emb-ollama', label: 'Ollama BGE-M3', kind: 'embedding', base_url: 'http://localhost:11434', model: 'bge-m3', hint: '先 ollama pull bge-m3，API Key 填 "ollama"' },
  { id: 'emb-siliconflow', label: '硅基流动 BGE-M3', kind: 'embedding', base_url: 'https://api.siliconflow.cn/v1', model: 'BAAI/bge-m3' },
  { id: 'emb-zhipu', label: '智谱 Embedding', kind: 'embedding', base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'embedding-3' },
  { id: 'emb-doubao', label: '火山方舟 Embedding', kind: 'embedding', base_url: 'https://ark.cn-beijing.volces.com/api/v3', model: 'doubao-embedding', hint: '在火山方舟控制台获取 Endpoint ID 作为 model 名' },
  { id: 'emb-openai', label: 'OpenAI Embedding', kind: 'embedding', base_url: 'https://api.openai.com/v1', model: 'text-embedding-3-small' },
  { id: 'emb-custom', label: '自定义 Embedding', kind: 'embedding', base_url: '', model: '' },
];

// ─── 测试结果指示器 ────────────────────────────────
function TestResultRow({ loading, result }: { loading: boolean; result: LLMTestResult | null }) {
  if (loading) {
    return (
      <div className="flex items-center gap-1.5 text-xs text-stone-500">
        <Loader2 size={12} className="animate-spin" />
        <span>测试中…</span>
      </div>
    );
  }
  if (!result) return null;
  return (
    <div className="space-y-1">
      <div className={`flex items-center gap-1.5 text-xs ${result.ok ? 'text-emerald-600' : 'text-red-500'}`}>
        {result.ok ? <CheckCircle2 size={12} /> : <XCircle size={12} />}
        <span>{result.message}</span>
      </div>
      {result.warning && (
        <div className="flex items-start gap-1.5 text-[11px] text-amber-600 leading-snug">
          <AlertTriangle size={12} className="shrink-0 mt-0.5" />
          <span>{result.warning}</span>
        </div>
      )}
    </div>
  );
}

// ─── 主组件（外壳）─────────────────────────────
// 用条件渲染保证每次 open=true 时重新 mount 内层，避免 useEffect 重置 state
export default function ApiKeySettingsModal({ open, onClose }: Props) {
  if (!open) return null;
  return <ApiKeySettingsContent onClose={onClose} />;
}

function ApiKeySettingsContent({ onClose }: { onClose: () => void }) {
  const [endpoints, setEndpoints] = useState<LLMEndpoint[]>([]);
  const [loadingList, setLoadingList] = useState(false);

  // 当前选中的端点 id；null = 新建模式
  const [selectedId, setSelectedId] = useState<number | null>(null);
  /** 页签：端点配置（现有能力）/ 任务分配（哪个任务用哪个模型） */
  const [tab, setTab] = useState<'ep' | 'task'>('ep');
  const [creatingKind, setCreatingKind] = useState<LLMEndpointKind | null>(null);

  // 表单字段
  const [name, setName] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [hint, setHint] = useState('');
  const [extractionMode, setExtractionMode] = useState('auto');
  const [protocol, setProtocol] = useState<LLMProtocol>('openai');
  // 文本端点专属：模型单次最大输出 tokens（空 = 不变/默认，0 = 清除回退默认）
  const [maxOutputTokens, setMaxOutputTokens] = useState('');

  // 拉取模型列表
  const [fetchedModels, setFetchedModels] = useState<string[] | null>(null);
  const [fetchModelsLoading, setFetchModelsLoading] = useState(false);

  // 操作状态
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [testLoading, setTestLoading] = useState(false);
  const [testResult, setTestResult] = useState<LLMTestResult | null>(null);

  // 测试只针对已保存配置；表单字段一旦改动，旧连通性结果不再代表当前输入。
  useEffect(() => setTestResult(null), [baseUrl, model, apiKey, protocol]);

  // 诊断
  const [diagRunning, setDiagRunning] = useState(false);
  const [diagChecks, setDiagChecks] = useState<DiagnosticsCheck[] | null>(null);

  // 当前选中的端点对象
  const selected = useMemo(
    () => (selectedId !== null ? endpoints.find((e) => e.id === selectedId) ?? null : null),
    [endpoints, selectedId],
  );

  const isCreating = selectedId === null && creatingKind !== null;
  const currentKind: LLMEndpointKind | null = selected?.kind ?? creatingKind;

  // 加载列表
  const reload = useCallback(async () => {
    setLoadingList(true);
    try {
      const list = await listLLMEndpoints();
      setEndpoints(list);
      // 第一次加载：自动选第一个，没有则进入"新建文本"模式
      setSelectedId((prev) => {
        if (prev !== null) return prev;
        return list.length > 0 ? list[0].id : null;
      });
      setCreatingKind((prev) => {
        if (prev !== null) return prev;
        return list.length === 0 ? 'text' : null;
      });
    } catch (err: unknown) {
      toast.error('加载端点失败', {
        description: errorMessage(err, '未知错误'),
      });
    } finally {
      setLoadingList(false);
    }
  }, []);

  // ── 模型能力：由 /probe 自动探测，不让用户手填 ────────────────
  const [probing, setProbing] = useState(false);
  const [probeNotes, setProbeNotes] = useState<string[]>([]);

  const handleProbe = useCallback(async () => {
    if (!selectedId) return;
    setProbing(true);
    try {
      const r = await probeLLMEndpoint(selectedId);
      setProbeNotes(r.notes ?? []);
      await reload();
      toast.success('能力已探测并保存', { description: '下次生成即按此生效' });
    } catch (err: unknown) {
      toast.error('探测失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setProbing(false);
    }
  }, [selectedId, reload]);

  const capChips: Array<{ text: string; tone: 'ok' | 'no' | 'plain' }> = (() => {
    const c = (selected?.capabilities ?? {}) as Record<string, unknown>;
    const out: Array<{ text: string; tone: 'ok' | 'no' | 'plain' }> = [];
    if (c.disable_thinking === true) out.push({ text: '可关思考', tone: 'ok' });
    else if (c.disable_thinking === false)
      out.push({ text: '不能关思考（自动限额）', tone: 'no' });
    if (c.thinking_enabled_ok === false)
      out.push({ text: '不接受 thinking 参数', tone: 'no' });
    if (c.thinks_by_default === true) out.push({ text: '默认先思考', tone: 'plain' });
    if (typeof c.structured_output === 'string')
      out.push({
        text: `结构化：${c.structured_output === 'prompt' ? '提示词 + 容错解析' : c.structured_output}`,
        tone: 'plain',
      });
    if (selected?.max_output_tokens)
      out.push({
        text: `最大输出 ${selected.max_output_tokens.toLocaleString()}`,
        tone: 'plain',
      });
    if (c.list_models === false) out.push({ text: '模型列表不可拉（手填）', tone: 'no' });
    if (out.length === 0 && selected) out.push({ text: '未探测 · 点右侧按钮探测', tone: 'plain' });
    return out;
  })();

  // 首次 mount 触发一次加载（reload 内部 setLoadingList / setEndpoints / setSelectedId）
  useEffect(() => {
    void reload();
  }, [reload]);

  // 切换选中 → 把字段填进表单（受控表单标准模式：外部数据变化驱动表单 reset）
  useEffect(() => {
    setTestResult(null);
    setApiKey('');
    setHint('');
    if (selected) {
      setName(selected.name);
      setBaseUrl(selected.base_url);
      setModel(selected.model);
      setExtractionMode(selected.extraction_mode || 'auto');
      setProtocol(selected.protocol || 'openai');
      setMaxOutputTokens(selected.max_output_tokens != null ? String(selected.max_output_tokens) : '');
    } else if (creatingKind) {
      setName('');
      setBaseUrl('');
      setModel('');
      setExtractionMode('json_schema');
      setProtocol('openai');
      setMaxOutputTokens('');
    }
  }, [selected, creatingKind]);


  // ─── 模板填充 ───────────────────────────────────
  const applyTemplate = (tpl: ServiceTemplate) => {
    setSelectedId(null);
    setCreatingKind(tpl.kind);
    setName(tpl.label === '自定义' || tpl.label === '自定义图像' ? '' : tpl.label);
    setBaseUrl(tpl.base_url);
    setModel(tpl.model);
    setApiKey('');
    setHint(tpl.hint ?? '');
    setProtocol(tpl.protocol ?? 'openai');
    setTestResult(null);
  };

  // ─── 保存 ──────────────────────────────────────
  const handleSave = async () => {
    if (!name.trim() || !baseUrl.trim() || !model.trim()) {
      toast.info('名称 / Base URL / Model 都必填');
      return;
    }
    if (!selected && !apiKey.trim()) {
      toast.info('新建端点时必须填写 API Key');
      return;
    }
    // 最大输出 tokens：空 = 不改/默认；0 = 清除；否则需为 ≥1024 的整数
    const parsedMax = maxOutputTokens.trim() === '' ? null : Number(maxOutputTokens.trim());
    if (parsedMax !== null && (!Number.isInteger(parsedMax) || (parsedMax !== 0 && parsedMax < 1024))) {
      toast.info('最大输出 tokens 需为不小于 1024 的整数（留空 = 默认，0 = 清除）');
      return;
    }
    setSaving(true);
    try {
      let result: LLMEndpoint;
      if (selected) {
        result = await patchLLMEndpoint(selected.id, {
          name: name.trim(),
          base_url: baseUrl.trim(),
          model: model.trim(),
          api_key: apiKey.trim() || undefined,
          extraction_mode: extractionMode,
          protocol,
          max_output_tokens: parsedMax ?? undefined,
        });
      } else if (creatingKind) {
        result = await createLLMEndpoint({
          kind: creatingKind,
          name: name.trim(),
          base_url: baseUrl.trim(),
          model: model.trim(),
          api_key: apiKey.trim(),
          extraction_mode: extractionMode,
          protocol,
          max_output_tokens: parsedMax,
          // 第一次新建当 kind 还没有任何端点时，自动激活
          is_active: endpoints.filter((e) => e.kind === creatingKind).length === 0,
        });
      } else {
        return;
      }
      setCreatingKind(null);
      setSelectedId(result.id);
      setApiKey('');
      toast.success('已保存');
      // 端点已经落库；账号状态刷新失败不能误报成“保存失败”，诱导重复新建。
      try {
        const me = await fetchMe();
        authStore.getState().setUser(me);
      } catch {
        toast.error('端点已保存，但账号状态刷新失败', { description: '重新打开设置即可刷新状态。' });
      }
      await reload();
    } catch (err: unknown) {
      toast.error('保存失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setSaving(false);
    }
  };

  // ─── 删除 ──────────────────────────────────────
  const handleDelete = async () => {
    if (!selected) return;
    if (!window.confirm(`确认删除端点「${selected.name}」？`)) return;
    setDeleting(true);
    try {
      await deleteLLMEndpoint(selected.id);
      toast.success('已删除');
      const me = await fetchMe();
      authStore.getState().setUser(me);
      setSelectedId(null);
      await reload();
    } catch (err: unknown) {
      toast.error('删除失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setDeleting(false);
    }
  };

  // ─── 激活 ──────────────────────────────────────
  const handleActivate = async (id: number) => {
    try {
      await activateLLMEndpoint(id);
      const me = await fetchMe();
      authStore.getState().setUser(me);
      await reload();
      toast.success('已切换为当前激活端点');
    } catch (err: unknown) {
      toast.error('切换失败', { description: errorMessage(err, '未知错误') });
    }
  };

  // ─── 测试连接 ──────────────────────────────────
  const handleTest = async () => {
    if (!selected) {
      toast.info('请先保存端点再测试');
      return;
    }
    setTestLoading(true);
    setTestResult(null);
    try {
      const r = await testLLMEndpoint(selected.id);
      setTestResult(r);
    } catch (err: unknown) {
      setTestResult({ ok: false, message: errorMessage(err, '请求失败') });
    } finally {
      setTestLoading(false);
    }
  };

  // ─── 拉取模型列表 ──────────────────────────────
  const handleFetchModels = async () => {
    if (!baseUrl.trim()) {
      toast.info('请先填写 Base URL');
      return;
    }
    // 编辑已有端点且 key 留空时，用已存端点（后端用 endpoint_id 解出 key）
    if (!selected && !apiKey.trim()) {
      toast.info('请先填写 API Key');
      return;
    }
    setFetchModelsLoading(true);
    setFetchedModels(null);
    try {
      const r = await listModels({
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        endpoint_id: selected?.id,
        protocol,
      });
      if (r.ok && r.models.length > 0) {
        setFetchedModels(r.models);
      } else {
        toast.error(r.message || '未能拉取到模型列表');
      }
    } catch (err: unknown) {
      toast.error('拉取失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setFetchModelsLoading(false);
    }
  };

  // 按 kind 分组
  const textEndpoints = endpoints.filter((e) => e.kind === 'text');
  const imageEndpoints = endpoints.filter((e) => e.kind === 'image');
  const embEndpoints = endpoints.filter((e) => e.kind === 'embedding');
  const textTemplates = TEMPLATES.filter((t) => t.kind === 'text');

  // ─── 诊断 ───
  const handleDiagnostics = useCallback(async () => {
    setDiagRunning(true);
    setDiagChecks(null);
    try {
      const result = await runDiagnostics();
      setDiagChecks(result.checks);
    } catch (err: unknown) {
      toast.error(errorMessage(err, '诊断请求失败'));
    } finally {
      setDiagRunning(false);
    }
  }, []);
  const imageTemplates = TEMPLATES.filter((t) => t.kind === 'image');
  const embTemplates = TEMPLATES.filter((t) => t.kind === 'embedding');

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm"
      onMouseDown={onClose}
    >
      <div
        className="bg-white rounded-xl shadow-2xl w-[860px] max-w-[94vw] h-[76vh] flex flex-col overflow-hidden"
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* 头 */}
        <div className="px-5 py-3.5 border-b border-stone-100 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Sparkles size={16} className="text-emerald-500" />
            <h2 className="text-base font-semibold text-stone-800">AI 模型设置</h2>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={handleDiagnostics}
              disabled={diagRunning}
              title="运行系统诊断"
              className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-emerald-600 transition disabled:opacity-50"
            >
              {diagRunning ? <Loader2 size={16} className="animate-spin" /> : <RefreshCw size={16} />}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg text-stone-400 hover:bg-stone-100 hover:text-stone-600"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* 页签：端点配置 → 任务分配 */}
        <div className="px-5 border-b border-stone-100 flex gap-5">
          {([['ep', '端点配置'], ['task', '任务分配']] as const).map(([k, label]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k)}
              className={`py-2.5 text-[13px] border-b-2 -mb-px transition ${
                tab === k
                  ? 'border-emerald-600 text-stone-800 font-medium'
                  : 'border-transparent text-stone-400 hover:text-stone-600'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* 诊断结果 */}
        {diagChecks && (
          <div className="px-5 py-3 border-b border-stone-100 space-y-2 bg-stone-50/30">
            {diagChecks.map((c) => (
              <div
                key={c.name}
                className={`flex items-start gap-2 rounded-lg border px-3 py-1.5 text-[13px] ${
                  c.ok ? 'border-emerald-200 bg-emerald-50' : 'border-red-200 bg-red-50'
                }`}
              >
                {c.ok ? (
                  <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-emerald-600" />
                ) : (
                  <XCircle size={14} className="mt-0.5 shrink-0 text-red-500" />
                )}
                <div className="min-w-0">
                  <span className={`font-medium ${c.ok ? 'text-emerald-800' : 'text-red-800'}`}>
                    {c.name}
                  </span>
                  <span className="ml-2 text-stone-400">{c.latency_ms}ms</span>
                  <span className="mx-1 text-stone-300">·</span>
                  <span className={c.ok ? 'text-emerald-700' : 'text-red-600'}>{c.detail}</span>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* body：左 list / 右 form */}
        <div className={tab === 'ep' ? 'flex-1 flex overflow-hidden' : 'hidden'}>
          {/* 左侧端点列表 */}
          <aside className="w-[260px] border-r border-stone-100 bg-stone-50/40 overflow-y-auto p-3 flex flex-col gap-3">
            <EndpointGroup
              title="文本模型"
              kind="text"
              items={textEndpoints}
              selectedId={selectedId}
              creatingKind={creatingKind}
              onSelect={(id) => {
                setSelectedId(id);
                setCreatingKind(null);
              }}
              onAdd={() => {
                setSelectedId(null);
                setCreatingKind('text');
                setName('');
                setBaseUrl('');
                setModel('');
                setApiKey('');
                setHint('');
              }}
              onActivate={handleActivate}
            />
            <EndpointGroup
              title="图像模型"
              kind="image"
              items={imageEndpoints}
              selectedId={selectedId}
              creatingKind={creatingKind}
              onSelect={(id) => {
                setSelectedId(id);
                setCreatingKind(null);
              }}
              onAdd={() => {
                setSelectedId(null);
                setCreatingKind('image');
                setName('');
                setBaseUrl('');
                setModel('');
                setApiKey('');
                setHint('');
              }}
              onActivate={handleActivate}
            />
            <EndpointGroup
              title="Embedding 模型"
              kind="embedding"
              items={embEndpoints}
              selectedId={selectedId}
              creatingKind={creatingKind}
              onSelect={(id) => {
                setSelectedId(id);
                setCreatingKind(null);
              }}
              onAdd={() => {
                setSelectedId(null);
                setCreatingKind('embedding');
                setName('');
                setBaseUrl('');
                setModel('');
                setApiKey('');
                setHint('');
              }}
              onActivate={handleActivate}
            />
            {loadingList && (
              <div className="flex items-center gap-2 text-xs text-stone-400 px-2">
                <Loader2 size={12} className="animate-spin" />
                加载中…
              </div>
            )}
            <ThinkingModeCard />
          </aside>

          {/* 右侧编辑区 */}
          <main className="flex-1 overflow-y-auto p-5">
            {!selected && !isCreating ? (
              <div className="h-full flex flex-col items-center justify-center text-stone-400 text-sm gap-2">
                <Sparkles size={28} />
                <p>左侧选择一个端点编辑，或点 + 新建</p>
              </div>
            ) : (
              <div className="flex flex-col gap-4">
                {/* 模板按钮（仅新建时显示） */}
                {isCreating && currentKind && (
                  <div>
                    <p className="text-xs text-stone-500 mb-2">从模板快速填充：</p>
                    <div className="flex flex-wrap gap-1.5">
                      {(currentKind === 'text' ? textTemplates : currentKind === 'image' ? imageTemplates : embTemplates).map((tpl) => (
                        <button
                          key={tpl.id}
                          type="button"
                          onClick={() => applyTemplate(tpl)}
                          className="px-3 py-1.5 rounded-lg text-xs border border-stone-200 bg-white hover:border-emerald-300 hover:bg-emerald-50/50 hover:text-emerald-700 transition"
                        >
                          {tpl.label}
                        </button>
                      ))}
                    </div>
                    {hint && (
                      <p className="mt-2 text-xs text-amber-600 bg-amber-50 px-3 py-1.5 rounded-lg">
                        {hint}
                      </p>
                    )}
                  </div>
                )}

                {/* 标题状态 */}
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-stone-700">
                    {selected ? `编辑 · ${selected.name}` : `新建${currentKind === 'image' ? '图像' : currentKind === 'embedding' ? 'Embedding' : '文本'}端点`}
                  </h3>
                  {selected?.is_active && (
                    <span className="text-xs text-emerald-600 font-medium px-2 py-0.5 bg-emerald-50 rounded">
                      当前激活
                    </span>
                  )}
                </div>

                {/* 表单 */}
                <FormField label="名称（自定义）" required>
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="例如：火山豆包"
                    maxLength={60}
                    className="form-input"
                  />
                </FormField>

                {(selected?.kind === 'text' || creatingKind === 'text') && (
                  <FormField label="接口协议（决定 URL 路径与可用参数，先定它）">
                    <select
                      value={protocol}
                      onChange={(e) => setProtocol(e.target.value as LLMProtocol)}
                      className="form-input text-xs"
                    >
                      <option value="anthropic">Anthropic 原生（/v1/messages）</option>
                      <option value="openai">OpenAI 兼容（/chat/completions）</option>
                    </select>
                  </FormField>
                )}

                <FormField label="Base URL" required>
                  <input
                    value={baseUrl}
                    onChange={(e) => setBaseUrl(e.target.value)}
                    placeholder={protocol === 'anthropic' ? 'https://api.anthropic.com' : '例如：https://api.deepseek.com/v1'}
                    className="form-input font-mono text-xs"
                  />
                </FormField>

                <FormField label="Model（模型名 / Endpoint ID）" required>
                  <div className="flex items-center gap-2">
                    <input
                      value={model}
                      onChange={(e) => setModel(e.target.value)}
                      placeholder={protocol === 'anthropic' ? 'claude-sonnet-4-20250514' : '例如：deepseek-chat / doubao-seed-1-6-250615'}
                      className="form-input font-mono text-xs flex-1 min-w-0"
                    />
                    <button
                      type="button"
                      onClick={handleFetchModels}
                      disabled={fetchModelsLoading}
                      title="从该服务商拉取模型列表（要求已填 Base URL + API Key）"
                      className="px-3 py-2 rounded-lg shrink-0 bg-white border border-stone-200 text-stone-600 text-xs font-medium hover:border-violet-300 hover:text-violet-600 disabled:opacity-40 transition flex items-center gap-1.5"
                    >
                      {fetchModelsLoading ? (
                        <Loader2 size={12} className="animate-spin" />
                      ) : (
                        <Sparkles size={12} />
                      )}
                      拉取模型
                    </button>
                  </div>
                </FormField>

                {(selected?.kind === 'text' || creatingKind === 'text') && (
                  <>
                    {/* 模型能力：探测得出，不由用户填写 */}
                    <div className="rounded-lg border border-stone-200 bg-stone-50/60 p-3 flex flex-col gap-2">
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-semibold text-stone-700">模型能力</span>
                        <span className="text-[10px] text-stone-400">
                          保存后自动探测，无需手填
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {capChips.map((chip) => (
                          <span
                            key={chip.text}
                            className={`text-[11px] px-2 py-0.5 rounded-full border ${
                              chip.tone === 'ok'
                                ? 'border-emerald-300 bg-emerald-50 text-emerald-700'
                                : chip.tone === 'no'
                                  ? 'border-amber-200 bg-amber-50 text-amber-600'
                                  : 'border-stone-200 bg-white text-stone-600'
                            }`}
                          >
                            {chip.text}
                          </span>
                        ))}
                      </div>
                      {selected && (
                        <button
                          type="button"
                          onClick={() => void handleProbe()}
                          disabled={probing}
                          className="self-start px-3 py-1.5 rounded-lg border border-stone-200 bg-white text-xs text-stone-600 hover:border-emerald-300 hover:text-emerald-700 transition disabled:opacity-50 flex items-center gap-1.5"
                        >
                          {probing && <Loader2 size={12} className="animate-spin" />}
                          {probing ? '探测中…（约 3~9 秒）' : '重新探测能力'}
                        </button>
                      )}
                      {probeNotes.length > 0 && (
                        <ul className="text-[11px] text-stone-500 leading-relaxed list-disc pl-4 space-y-0.5">
                          {probeNotes.slice(0, 6).map((n, i) => (
                            <li key={i}>{n}</li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <details className="rounded-lg border border-dashed border-stone-200 px-3 py-2">
                      <summary className="text-xs text-stone-500 cursor-pointer select-none">
                        高级（一般不用动；以下两项都是模型属性，填错会让上游 400 或静默失效）
                      </summary>
                      <div className="mt-3 flex flex-col gap-3">
                        <FormField label="结构化提取模式">
                          <select
                            value={extractionMode}
                            onChange={(e) => setExtractionMode(e.target.value)}
                            className="form-input text-xs"
                          >
                            <option value="auto">自动（按探测结果）</option>
                            <option value="prompt">仅提示词 + 容错解析</option>
                            <option value="json_object">json_object</option>
                            <option value="json_schema">json_schema</option>
                          </select>
                        </FormField>

                        <FormField label="单次最大输出 tokens（留空 = 自动/探测值）">
                          <input
                            value={maxOutputTokens}
                            onChange={(e) => setMaxOutputTokens(e.target.value.replace(/[^0-9]/g, ''))}
                            inputMode="numeric"
                            placeholder="留空即用探测出的上限（如 131072 / 262144）"
                            className="form-input font-mono text-xs"
                          />
                        </FormField>
                      </div>
                    </details>
                  </>
                )}

                <FormField
                  label={`API Key${selected ? '（留空则保持不变）' : ''}`}
                  required={!selected}
                >
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={selected ? `当前：${selected.api_key_masked}` : 'sk-...'}
                    className="form-input font-mono text-xs"
                    autoComplete="off"
                  />
                </FormField>

                {/* 操作 */}
                <div className="flex items-center gap-2 pt-2 border-t border-stone-100 mt-2">
                  <button
                    type="button"
                    onClick={handleSave}
                    disabled={saving}
                    className="px-4 py-2 rounded-lg bg-emerald-500 text-white text-xs font-medium hover:bg-emerald-600 disabled:bg-stone-200 disabled:text-stone-400 transition flex items-center gap-1.5"
                  >
                    {saving && <Loader2 size={12} className="animate-spin" />}
                    保存
                  </button>
                  <button
                    type="button"
                    onClick={handleTest}
                    disabled={testLoading || !selected}
                    title={selected ? '仅测试已保存的端点设置；表单未保存修改不参与' : '请先保存再测试'}
                    className="px-4 py-2 rounded-lg bg-white border border-stone-200 text-stone-700 text-xs font-medium hover:bg-stone-50 disabled:opacity-40 disabled:cursor-not-allowed transition"
                  >
                    测试已保存连接
                  </button>
                  {selected && (
                    <button
                      type="button"
                      onClick={handleDelete}
                      disabled={deleting}
                      className="ml-auto px-3 py-2 rounded-lg text-xs text-red-500 hover:bg-red-50 disabled:opacity-40 transition flex items-center gap-1.5"
                    >
                      <Trash2 size={12} />
                      删除
                    </button>
                  )}
                </div>

                <TestResultRow loading={testLoading} result={testResult} />

                {/* 拉取到的模型列表选择器 */}
                {fetchedModels && fetchedModels.length > 0 && (
                  <div className="border border-violet-100 bg-violet-50/40 rounded-lg p-3 space-y-2">
                    <div className="flex items-center justify-between">
                      <p className="text-xs font-medium text-stone-600">
                        从该服务商拉取到 {fetchedModels.length} 个模型，点击任一个即可选用：
                      </p>
                      <button
                        type="button"
                        onClick={() => setFetchedModels(null)}
                        className="text-[11px] text-stone-400 hover:text-stone-600"
                      >
                        收起
                      </button>
                    </div>
                    <div className="max-h-40 overflow-y-auto flex flex-col gap-1">
                      {fetchedModels.map((mid) => (
                        <button
                          key={mid}
                          type="button"
                          onClick={() => {
                            setModel(mid);
                            setFetchedModels(null);
                          }}
                          className={`text-left px-3 py-1.5 rounded-lg text-xs font-mono truncate border transition ${
                            model === mid
                              ? 'border-violet-300 bg-violet-100 text-violet-700'
                              : 'border-stone-200 bg-white text-stone-600 hover:border-violet-300 hover:text-violet-700'
                          }`}
                          title={mid}
                        >
                          {mid}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </main>
        </div>

        {/* 任务分配面板（页签 task 时显示） */}
        {tab === 'task' && <TaskRoutingPanel />}
      </div>

      <style>{`
        .form-input {
          width: 100%;
          padding: 8px 10px;
          border: 1px solid #e7e5e4;
          border-radius: 8px;
          font-size: 13px;
          background: white;
          transition: border-color 120ms;
        }
        .form-input:focus {
          outline: none;
          border-color: #a78bfa;
          box-shadow: 0 0 0 3px rgba(167, 139, 250, 0.12);
        }
      `}</style>
    </div>
  );
}

// ─── 子组件：FormField ─────────────────────────
function FormField({
  label,
  required,
  children,
}: {
  label: string;
  required?: boolean;
  children: React.ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs text-stone-600 font-medium">
        {label}
        {required && <span className="text-red-400 ml-0.5">*</span>}
      </span>
      {children}
    </label>
  );
}

// ─── 子组件：端点列表组 ────────────────────────
interface EndpointGroupProps {
  title: string;
  kind: LLMEndpointKind;
  items: LLMEndpoint[];
  selectedId: number | null;
  creatingKind: LLMEndpointKind | null;
  onSelect: (id: number) => void;
  onAdd: () => void;
  onActivate: (id: number) => void;
}

function EndpointGroup({
  title,
  kind,
  items,
  selectedId,
  creatingKind,
  onSelect,
  onAdd,
  onActivate,
}: EndpointGroupProps) {
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between px-2">
        <span className="text-[11px] uppercase tracking-wide text-stone-400 font-semibold">{title}</span>
        <button
          type="button"
          onClick={onAdd}
          title="新建"
          className="p-1 rounded text-stone-400 hover:bg-stone-100 hover:text-emerald-500"
        >
          <Plus size={12} />
        </button>
      </div>
      {items.length === 0 ? (
        <div
          className={`text-xs text-stone-400 italic px-3 py-2 rounded-lg border border-dashed ${
            creatingKind === kind ? 'border-emerald-300 bg-emerald-50/40' : 'border-stone-200'
          }`}
        >
          {creatingKind === kind ? '↑ 在右侧填表后保存' : '尚未添加，点 + 新建'}
        </div>
      ) : (
        items.map((e) => {
          const isSelected = selectedId === e.id;
          return (
            <button
              key={e.id}
              type="button"
              onClick={() => onSelect(e.id)}
              className={`group text-left px-3 py-2 rounded-lg flex items-center gap-2 transition ${
                isSelected ? 'bg-emerald-100 text-emerald-900' : 'hover:bg-stone-100'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  e.is_active ? 'bg-emerald-500' : 'bg-stone-300'
                }`}
                title={e.is_active ? '当前激活' : '未激活'}
              />
              <div className="flex-1 min-w-0">
                <div className="text-sm truncate">{e.name}</div>
                <div className="text-[11px] text-stone-400 truncate font-mono">{e.model}</div>
              </div>
              {e.is_active ? (
                <span className="text-[10px] text-emerald-500 font-medium">当前</span>
              ) : (
                <button
                  type="button"
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onActivate(e.id);
                  }}
                  title="设为激活"
                  className="text-[11px] text-emerald-500 hover:text-emerald-700 font-medium transition"
                >
                  激活
                </button>
              )}
            </button>
          );
        })
      )}
    </div>
  );
}


// ─── 子组件：思考模式卡片 ───────────────────────

const THINKING_OPTIONS: Array<{ budget: number; label: string; desc: string }> = [
  { budget: 0, label: '关闭', desc: '最快最省，结构化任务推荐' },
  { budget: 2048, label: '均衡', desc: '默认：质量与速度平衡' },
  { budget: 4096, label: '深度', desc: '创作质量优先，慢约2-3倍' },
  { budget: 8192, label: '最强', desc: '构思最充分，最慢最贵' },
];

function ThinkingModeCard() {
  const [budget, setBudget] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    getThinkingMode().then((r) => setBudget(r.budget)).catch(() => setBudget(2048));
  }, []);

  if (budget === null) return null;

  const save = async (b: number) => {
    if (b === budget) return;
    setSaving(true);
    try {
      await setThinkingMode(b);
      setBudget(b);
      toast.success('思考模式已更新', { description: '下一轮生成生效' });
    } catch {
      toast.error('设置失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="rounded-xl border border-stone-200 bg-white p-3 flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <span className="text-xs font-bold text-stone-700">思考模式</span>
        <span className="text-[10px] text-stone-400">对概念/创作类任务生效</span>
      </div>
      <div className="grid grid-cols-2 gap-1.5">
        {THINKING_OPTIONS.map((o) => (
          <button
            key={o.budget}
            disabled={saving}
            onClick={() => void save(o.budget)}
            className={`rounded-lg border px-2 py-1.5 text-left transition ${
              budget === o.budget
                ? 'border-emerald-400 bg-emerald-50'
                : 'border-stone-200 hover:border-emerald-300'
            } ${saving ? 'opacity-60 cursor-not-allowed' : ''}`}
            title={o.desc}
          >
            <div className="text-[11px] font-semibold text-stone-700">{o.label}</div>
            <div className="text-[10px] text-stone-400 leading-snug">{o.desc}</div>
          </button>
        ))}
      </div>
    </div>
  );
}


// ─── 任务分配：哪个写作任务用哪个模型 ──────────────────────────────
//
// 背景：后端早已支持按任务槽位路由（user_task_models + get_text_config_for_task +
// build_task_config_map），但前端此前**只有写作页的 ComposerBar 能改 agent 一个槽位**，
// 另外 4 个（节拍/正文/修订/检测）没有入口 —— 于是「设置里换模型」实际只影响激活端点，
// 正文永远跟着它走。这个面板把 5 个槽位补齐。
function TaskRoutingPanel() {
  const [rows, setRows] = useState<TaskModel[]>([]);
  const [endpoints, setEndpoints] = useState<LLMEndpoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [tms, eps] = await Promise.all([listTaskModels(), listLLMEndpoints()]);
      setRows(tms);
      setEndpoints(eps.filter((e) => e.kind === 'text'));
    } catch (err: unknown) {
      toast.error('加载任务分配失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const active = endpoints.find((e) => e.is_active);
  const nameOf = (id: number | null) =>
    id == null ? `跟随激活端点（${active?.name ?? '未配置'}）` : (endpoints.find((e) => e.id === id)?.name ?? '（已删除）');

  const setRow = (task: string, endpointId: number | null) =>
    setRows((prev) => prev.map((r) => (r.task === task ? { ...r, endpoint_id: endpointId } : r)));

  const save = async () => {
    setSaving(true);
    try {
      await Promise.all(rows.map((r) => setTaskModel(r.task, r.endpoint_id)));
      toast.success('任务分配已保存', { description: '下一轮生成生效' });
    } catch (err: unknown) {
      toast.error('保存失败', { description: errorMessage(err, '未知错误') });
    } finally {
      setSaving(false);
    }
  };

  const applyRecommended = () => {
    // 推荐：结构化短任务（节拍/检测）用最便宜且能关思考的模型；正文/修订/对话用同一个强模型。
    // 具体模型名按「同 base_url + 同 key，只换模型名」的用法，可在下拉里随时改。
    const cheap = endpoints.find((e) => e.model.includes('flash')) ?? endpoints[0];
    const strong =
      endpoints.find((e) => e.model.includes('v4-pro')) ??
      endpoints.find((e) => e.model.includes('pro')) ??
      endpoints[0];
    if (!cheap || !strong) return;
    setRows((prev) =>
      prev.map((r) =>
        r.task === 'beats' || r.task === 'check'
          ? { ...r, endpoint_id: cheap.id }
          : { ...r, endpoint_id: strong.id },
      ),
    );
  };

  const followActive = () => setRows((prev) => prev.map((r) => ({ ...r, endpoint_id: null })));

  if (loading) {
    return (
      <div className="flex-1 flex items-center justify-center text-stone-400 text-sm gap-2">
        <Loader2 size={14} className="animate-spin" /> 加载任务分配…
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto p-5">
      <p className="text-xs text-stone-500 leading-relaxed mb-4">
        每个写作任务可以单独指定模型；未指定 = <span className="font-medium">跟随激活端点</span>。
        对话编排、正文、修订建议用同一个强模型；节拍卡与检测是结构化短任务，便宜快的即可。
      </p>

      <div className="flex flex-col">
        {rows.map((r) => (
          <div
            key={r.task}
            className="flex items-center gap-3 py-3 border-b border-stone-100 last:border-b-0"
          >
            <div className="w-[120px] shrink-0">
              <div className="text-[13px] font-medium text-stone-700">{r.label}</div>
              <div className="text-[10px] text-stone-400 font-mono">{r.task}</div>
            </div>
            <select
              value={r.endpoint_id ?? ''}
              onChange={(e) => setRow(r.task, e.target.value === '' ? null : Number(e.target.value))}
              className="flex-1 min-w-0 form-input text-xs"
            >
              <option value="">跟随激活端点（{active?.model ?? '未配置'}）</option>
              {endpoints.map((ep) => (
                <option key={ep.id} value={ep.id}>
                  {ep.name} · {ep.model}
                </option>
              ))}
            </select>
            <div className="w-[190px] shrink-0 text-[11px] text-stone-400 truncate" title={nameOf(r.endpoint_id)}>
              实际用 {r.endpoint_id == null ? (active?.model ?? '—') : (endpoints.find((e) => e.id === r.endpoint_id)?.model ?? '—')}
            </div>
          </div>
        ))}
      </div>

      <div className="flex items-center gap-2 pt-4 mt-2 border-t border-stone-100">
        <button
          type="button"
          onClick={() => void save()}
          disabled={saving}
          className="px-4 py-2 rounded-lg bg-emerald-500 text-white text-xs font-medium hover:bg-emerald-600 disabled:bg-stone-200 disabled:text-stone-400 transition flex items-center gap-1.5"
        >
          {saving && <Loader2 size={12} className="animate-spin" />}
          保存任务分配
        </button>
        <button
          type="button"
          onClick={applyRecommended}
          className="px-4 py-2 rounded-lg bg-white border border-stone-200 text-stone-700 text-xs font-medium hover:bg-stone-50 transition"
        >
          套用推荐方案
        </button>
        <button
          type="button"
          onClick={followActive}
          className="px-4 py-2 rounded-lg bg-white border border-stone-200 text-stone-700 text-xs font-medium hover:bg-stone-50 transition"
        >
          全部跟随激活端点
        </button>
      </div>

      <div className="mt-4 rounded-lg bg-amber-50 text-amber-600 text-[11px] leading-relaxed px-3 py-2">
        <span className="font-medium">激活端点</span>（当前 {active?.model ?? '未配置'}）不只决定这里的「跟随」——
        写作页问答、润色、风格、创作材料等非写作调用点也用它。换它会一起影响它们。
      </div>
      <div className="mt-2 rounded-lg bg-stone-50 border border-stone-100 text-stone-500 text-[11px] leading-relaxed px-3 py-2">
        模型能力由「端点配置」页的探测得出（例如能否关闭思考）。判定依据：同模型同提示同字数，
        开思考 51.6s / 关思考 12.0s，因此正文与修订已默认关思考。
      </div>
    </div>
  );
}
