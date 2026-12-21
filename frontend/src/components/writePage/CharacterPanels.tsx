/**
 * 角色管理相关面板。
 *
 * 数据由 Story.characters API 持久化，组件只负责编辑交互。
 *
 * 组件树：
 *   CharacterListEditorPanel
 *     └── CharacterRoleSection × 2 (主要 / 次要)
 *           └── CharacterSummaryCard × N
 *   CharacterEditPanel (编辑单个角色)
 *     └── CharacterInput / CharacterTextarea
 */
import { useEffect, useState } from 'react';
import { GripVertical, Loader2, Plus, RotateCcw, Trash2 } from 'lucide-react';
import type { CharacterOption, CharacterRoleType } from './types';

interface CharacterListProps {
  characters: CharacterOption[];
  onAddCharacter: (roleType: CharacterRoleType) => void;
  onGenerateCharacter: (roleType: CharacterRoleType) => void;
  onEditCharacter: (character: CharacterOption) => void;
  onDeleteCharacter: (characterId: string) => void;
  onBack: () => void;
  onReload: () => void;
  loading: boolean;
  saving: boolean;
  generatingRole: CharacterRoleType | null;
}

export function CharacterListEditorPanel({
  characters,
  onAddCharacter,
  onGenerateCharacter,
  onEditCharacter,
  onDeleteCharacter,
  onBack,
  onReload,
  loading,
  saving,
  generatingRole,
}: CharacterListProps) {
  const mainCharacters = characters.filter((character) => character.roleType === 'main');
  const secondaryCharacters = characters.filter((character) => character.roleType === 'secondary');

  return (
    <div className="h-full flex flex-col min-w-0 rounded-xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
      <header className="h-14 border-b border-stone-200/70 px-6 flex items-center justify-between shrink-0">
        <div className="text-lg font-bold text-stone-900">角色</div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onReload}
            disabled={loading}
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-stone-200 bg-white text-stone-500 hover:bg-stone-50"
            title="从后端重新加载"
          >
            {loading ? <Loader2 size={16} className="animate-spin" /> : <RotateCcw size={16} />}
          </button>
          <button type="button" className="rounded-lg bg-white px-4 py-2 text-sm font-bold text-stone-900 shadow-sm">
            角色列表
          </button>
          {saving && <span className="text-xs text-stone-400">保存中…</span>}
          <button
            type="button"
            onClick={onBack}
            className="ml-2 inline-flex h-9 items-center rounded-lg border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
          >
            返回
          </button>
        </div>
      </header>
      <main className="flex-1 overflow-y-auto px-8 py-7">
        <div className="max-w-[900px] space-y-8">
          <CharacterRoleSection
            title="主要角色"
            roleType="main"
            characters={mainCharacters}
            onAddCharacter={onAddCharacter}
            onGenerateCharacter={onGenerateCharacter}
            onEditCharacter={onEditCharacter}
            onDeleteCharacter={onDeleteCharacter}
            generating={generatingRole === 'main'}
          />
          <CharacterRoleSection
            title="次要角色"
            roleType="secondary"
            characters={secondaryCharacters}
            onAddCharacter={onAddCharacter}
            onGenerateCharacter={onGenerateCharacter}
            onEditCharacter={onEditCharacter}
            onDeleteCharacter={onDeleteCharacter}
            generating={generatingRole === 'secondary'}
          />
        </div>
      </main>
    </div>
  );
}

function CharacterRoleSection({
  title,
  roleType,
  characters,
  onAddCharacter,
  onGenerateCharacter,
  onEditCharacter,
  onDeleteCharacter,
  generating,
}: {
  title: string;
  roleType: CharacterRoleType;
  characters: CharacterOption[];
  onAddCharacter: (roleType: CharacterRoleType) => void;
  onGenerateCharacter: (roleType: CharacterRoleType) => void;
  onEditCharacter: (character: CharacterOption) => void;
  onDeleteCharacter: (characterId: string) => void;
  generating: boolean;
}) {
  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-bold text-stone-900">{title}</h2>
        <div className="flex items-center gap-5">
          <button
            type="button"
            onClick={() => onAddCharacter(roleType)}
            className="inline-flex items-center gap-1 text-sm font-medium text-stone-900"
          >
            <Plus size={15} /> 添加角色
          </button>
          <button
            type="button"
            onClick={() => onGenerateCharacter(roleType)}
            disabled={generating}
            className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-bold text-white hover:bg-emerald-600"
          >
            {generating ? '生成中…' : '生成角色'}
          </button>
        </div>
      </div>
      {characters.length === 0 ? (
        <div className="rounded-lg border border-dashed border-stone-200 px-4 py-8 text-center text-sm text-stone-400">
          还没有角色，可以手动添加或让懒懒生成。
        </div>
      ) : <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {characters.map((character) => (
          <CharacterSummaryCard
            key={character.id}
            character={character}
            onEditCharacter={onEditCharacter}
            onDeleteCharacter={onDeleteCharacter}
          />
        ))}
      </div>}
    </section>
  );
}

function CharacterSummaryCard({
  character,
  onEditCharacter,
  onDeleteCharacter,
}: {
  character: CharacterOption;
  onEditCharacter: (character: CharacterOption) => void;
  onDeleteCharacter: (characterId: string) => void;
}) {
  return (
    <article
      onDoubleClick={() => onEditCharacter(character)}
      className="rounded-xl border border-stone-200 bg-white px-4 py-3 cursor-default hover:border-emerald-200 hover:bg-emerald-50/30"
      title="双击编辑角色"
    >
      <div className="flex items-start gap-2">
        <GripVertical size={15} className="mt-0.5 text-stone-300" />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <span className="truncate text-sm font-bold text-stone-900">{character.name}</span>
            <span className="text-xs text-stone-500">{character.gender}</span>
          </div>
          <div className="mt-2 text-sm text-stone-700">性格：{character.personality}</div>
          <div className="mt-1 text-xs text-stone-400">标签：{character.tag}</div>
        </div>
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onDeleteCharacter(character.id);
          }}
          className="rounded-md p-1 text-stone-400 hover:bg-stone-50 hover:text-stone-700"
          title="删除角色"
        >
          <Trash2 size={15} />
        </button>
      </div>
    </article>
  );
}

interface CharacterEditProps {
  character: CharacterOption;
  onBack: () => void;
  onSave: (character: CharacterOption) => void;
  saving: boolean;
}

export function CharacterEditPanel({ character, onBack, onSave, saving }: CharacterEditProps) {
  const [draft, setDraft] = useState(character);

  useEffect(() => setDraft(character), [character]);

  const update = (patch: Partial<CharacterOption>) => setDraft((current) => ({ ...current, ...patch }));

  return (
    <div className="h-full flex flex-col min-w-0 rounded-xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
      <header className="h-14 border-b border-stone-200/70 px-6 flex items-center justify-between shrink-0">
        <div>
          <div className="text-lg font-bold text-stone-900">编辑角色</div>
          <div className="text-xs text-stone-400">{character.roleType === 'main' ? '主要角色' : '次要角色'}</div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDraft(character)}
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-stone-200 bg-white text-stone-500 hover:bg-stone-50"
            title="重置"
          >
            <RotateCcw size={16} />
          </button>
          <button
            type="button"
            onClick={onBack}
            className="inline-flex h-9 items-center rounded-lg border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
          >
            返回
          </button>
          <button
            type="button"
            onClick={() => onSave(draft)}
            disabled={saving || !draft.name.trim()}
            className="inline-flex h-9 items-center rounded-lg bg-emerald-500 px-4 text-sm font-medium text-white hover:bg-emerald-600"
          >
            {saving ? '保存中…' : '保存'}
          </button>
        </div>
      </header>

      <main className="flex-1 overflow-y-auto px-8 py-7">
        <div className="max-w-[860px] space-y-7">
          <CharacterInput label="角色名称" value={draft.name} onChange={(name) => update({ name })} />
          <section>
            <div className="mb-3 text-sm font-bold text-stone-900">性别</div>
            <div className="flex items-center gap-4 text-sm font-medium text-stone-700">
              {['男', '女', '未知'].map((gender) => (
                <label key={gender} className="inline-flex items-center gap-2">
                  <input
                    type="radio"
                    name="characterGender"
                    checked={draft.gender === gender}
                    onChange={() => update({ gender: gender as CharacterOption['gender'] })}
                    className="h-4 w-4 accent-emerald-500"
                  />
                  {gender}
                </label>
              ))}
            </div>
          </section>
          <CharacterTextarea label="性格" value={draft.personality} onChange={(personality) => update({ personality })} rows={3} />
          <CharacterInput label="标签" value={draft.tag} onChange={(tag) => update({ tag })} />
          <CharacterTextarea label="背景" value={draft.background ?? ''} onChange={(background) => update({ background })} placeholder="填写角色过往经历、家庭、秘密、动机等" rows={4} />
          <section className="space-y-3 rounded-xl border border-stone-200 bg-white p-4">
            <h3 className="text-sm font-bold text-stone-900">人物动机 <span className="text-xs font-normal text-stone-600">选填</span></h3>
            {([
              ['innerConflict', '内部矛盾', '嘴上说不在乎，行动却暴露了什么？'],
              ['painPoint', '痛点经历与底线', '什么经历让这个人宁愿吃亏也不肯让步？'],
            ] as const).map(([key, label, placeholder]) => (
              <label key={key} className="block">
                <span className="mb-1.5 block text-xs font-medium text-stone-700">{label}</span>
                <textarea rows={2} maxLength={240} value={draft[key] ?? ''} placeholder={placeholder}
                  onChange={(event) => update({ [key]: event.target.value })}
                  className="w-full rounded-lg border border-stone-200 px-3 py-2 text-sm leading-6 focus-visible:outline-2 focus-visible:outline-emerald-600" />
              </label>
            ))}
          </section>
          <section className="space-y-3 rounded-xl border border-stone-200 bg-white p-4">
            <div>
              <div className="text-sm font-bold text-stone-900">说话声线</div>
              <div className="mt-0.5 text-xs text-stone-400">写正文时自动注入，区分角色口吻，避免全员慢半拍打哑谜</div>
            </div>
            <label className="block">
              <span className="mb-1.5 block text-xs font-medium text-stone-600">说话习惯 / 口癖</span>
              <input
                value={draft.speechHabit ?? ''}
                maxLength={120}
                onChange={(event) => update({ speechHabit: event.target.value })}
                className="h-10 w-full rounded-lg border border-stone-200 px-3 text-sm outline-none focus:border-emerald-400"
                placeholder="例如：句短直给、爱反问、习惯先报具体数字"
              />
            </label>
            <label className="block">
              <span className="mb-1.5 block text-xs font-medium text-stone-600">典型台词样例</span>
              <input
                value={draft.voiceSample ?? ''}
                maxLength={120}
                onChange={(event) => update({ voiceSample: event.target.value })}
                className="h-10 w-full rounded-lg border border-stone-200 px-3 text-sm outline-none focus:border-emerald-400"
                placeholder="例如：“账不对，差三块二，别跟我扯大局。”"
              />
            </label>
          </section>
          <section className="space-y-3 rounded-xl border border-stone-200 bg-white p-4">
            <div className="text-sm font-bold text-stone-900">人物关系</div>
            <textarea
              value={draft.relationships ?? ''}
              onChange={(event) => update({ relationships: event.target.value })}
              className="min-h-24 w-full resize-none rounded-lg border border-stone-200 px-3 py-2 text-sm outline-none focus:border-emerald-400"
              placeholder="描述两人关系，例如：竞争对手、暗恋对象、救命恩人"
            />
          </section>
        </div>
      </main>
    </div>
  );
}

function CharacterInput({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label className="block">
      <span className="mb-3 block text-sm font-bold text-stone-900">{label}</span>
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="h-11 w-full rounded-lg border border-stone-200 px-4 text-sm outline-none focus:border-emerald-400"
      />
    </label>
  );
}

function CharacterTextarea({
  label,
  value,
  onChange,
  placeholder,
  rows,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  rows: number;
}) {
  return (
    <label className="block">
      <span className="mb-3 block text-sm font-bold text-stone-900">{label}</span>
      <textarea
        rows={rows}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className="w-full resize-none rounded-lg border border-stone-200 px-4 py-3 text-sm outline-none focus:border-emerald-400"
      />
    </label>
  );
}
