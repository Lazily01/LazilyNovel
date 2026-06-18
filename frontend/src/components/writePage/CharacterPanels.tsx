/**
 * 角色管理相关面板。
 *
 * 当前是产品 mock 阶段（CHARACTER_OPTIONS 是写死的示例数据），后端字段尚未实现。
 * 等接入 Story.characters API 后，这些组件会接 props 拿真实数据。
 *
 * 组件树：
 *   CharacterListEditorPanel
 *     └── CharacterRoleSection × 2 (主要 / 次要)
 *           └── CharacterSummaryCard × N
 *   CharacterEditPanel (编辑单个角色)
 *     └── CharacterInput / CharacterTextarea
 */
import { GripVertical, Plus, RotateCcw, Trash2 } from 'lucide-react';
import { CHARACTER_OPTIONS, type CharacterOption, type CharacterRoleType } from './types';

interface CharacterListProps {
  characters: CharacterOption[];
  onAddCharacter: (roleType: CharacterRoleType) => void;
  onGenerateCharacter: (roleType: CharacterRoleType) => void;
  onEditCharacter: (character: CharacterOption) => void;
  onDeleteCharacter: (characterId: string) => void;
  onBack: () => void;
}

export function CharacterListEditorPanel({
  characters,
  onAddCharacter,
  onGenerateCharacter,
  onEditCharacter,
  onDeleteCharacter,
  onBack,
}: CharacterListProps) {
  const mainCharacters = characters.filter((character) => character.roleType === 'main');
  const secondaryCharacters = characters.filter((character) => character.roleType === 'secondary');

  return (
    <div className="h-full flex flex-col min-w-0 rounded-2xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
      <header className="h-14 border-b border-stone-200/70 px-6 flex items-center justify-between shrink-0">
        <div className="text-lg font-bold text-stone-900">角色</div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-stone-200 bg-white text-stone-500 hover:bg-stone-50"
            title="重置"
          >
            <RotateCcw size={16} />
          </button>
          <button type="button" className="rounded-lg bg-white px-4 py-2 text-sm font-bold text-stone-900 shadow-sm">
            角色列表
          </button>
          <button type="button" className="rounded-lg px-4 py-2 text-sm font-medium text-stone-400">
            人物关系
          </button>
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
          />
          <CharacterRoleSection
            title="次要角色"
            roleType="secondary"
            characters={secondaryCharacters}
            onAddCharacter={onAddCharacter}
            onGenerateCharacter={onGenerateCharacter}
            onEditCharacter={onEditCharacter}
            onDeleteCharacter={onDeleteCharacter}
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
}: {
  title: string;
  roleType: CharacterRoleType;
  characters: CharacterOption[];
  onAddCharacter: (roleType: CharacterRoleType) => void;
  onGenerateCharacter: (roleType: CharacterRoleType) => void;
  onEditCharacter: (character: CharacterOption) => void;
  onDeleteCharacter: (characterId: string) => void;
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
            className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-bold text-white hover:bg-emerald-600"
          >
            生成角色
          </button>
        </div>
      </div>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {characters.map((character) => (
          <CharacterSummaryCard
            key={character.id}
            character={character}
            onEditCharacter={onEditCharacter}
            onDeleteCharacter={onDeleteCharacter}
          />
        ))}
      </div>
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
}

export function CharacterEditPanel({ character, onBack }: CharacterEditProps) {
  return (
    <div className="h-full flex flex-col min-w-0 rounded-2xl border border-stone-200/80 shadow-sm overflow-hidden skin-surface">
      <header className="h-14 border-b border-stone-200/70 px-6 flex items-center justify-between shrink-0">
        <div>
          <div className="text-lg font-bold text-stone-900">编辑角色</div>
          <div className="text-xs text-stone-400">{character.roleType === 'main' ? '主要角色' : '次要角色'}</div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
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
            className="inline-flex h-9 items-center rounded-lg bg-emerald-500 px-4 text-sm font-medium text-white hover:bg-emerald-600"
          >
            保存
          </button>
        </div>
      </header>

      <main className="flex-1 overflow-y-auto px-8 py-7">
        <div className="max-w-[860px] space-y-7">
          <CharacterInput label="角色名称" defaultValue={character.name} />
          <section>
            <div className="mb-3 text-sm font-bold text-stone-900">性别</div>
            <div className="flex items-center gap-4 text-sm font-medium text-stone-700">
              {['男', '女', '未知'].map((gender) => (
                <label key={gender} className="inline-flex items-center gap-2">
                  <input
                    type="radio"
                    name="characterGender"
                    defaultChecked={character.gender === gender}
                    className="h-4 w-4 accent-emerald-500"
                  />
                  {gender}
                </label>
              ))}
            </div>
          </section>
          <CharacterTextarea label="性格" defaultValue={character.personality} rows={3} />
          <CharacterInput label="标签" defaultValue={character.tag} />
          <CharacterTextarea label="背景" defaultValue="" placeholder="填写角色过往经历、家庭、秘密、动机等" rows={4} />
          <section className="space-y-3 rounded-2xl border border-stone-200 bg-white p-4">
            <div className="text-sm font-bold text-stone-900">人物关系</div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <select className="h-10 rounded-lg border border-stone-200 bg-white px-3 text-sm text-stone-700 outline-none focus:border-emerald-400">
                <option>主要角色</option>
                <option>次要角色</option>
              </select>
              <select className="h-10 rounded-lg border border-stone-200 bg-white px-3 text-sm text-stone-700 outline-none focus:border-emerald-400">
                {CHARACTER_OPTIONS.map((option) => (
                  <option key={option.name}>{option.name}</option>
                ))}
              </select>
            </div>
            <textarea
              className="min-h-24 w-full resize-none rounded-lg border border-stone-200 px-3 py-2 text-sm outline-none focus:border-emerald-400"
              placeholder="描述两人关系，例如：竞争对手、暗恋对象、救命恩人"
            />
          </section>
        </div>
      </main>
    </div>
  );
}

function CharacterInput({ label, defaultValue }: { label: string; defaultValue: string }) {
  return (
    <label className="block">
      <span className="mb-3 block text-sm font-bold text-stone-900">{label}</span>
      <input
        defaultValue={defaultValue}
        className="h-11 w-full rounded-lg border border-stone-200 px-4 text-sm outline-none focus:border-emerald-400"
      />
    </label>
  );
}

function CharacterTextarea({
  label,
  defaultValue,
  placeholder,
  rows,
}: {
  label: string;
  defaultValue?: string;
  placeholder?: string;
  rows: number;
}) {
  return (
    <label className="block">
      <span className="mb-3 block text-sm font-bold text-stone-900">{label}</span>
      <textarea
        rows={rows}
        defaultValue={defaultValue}
        placeholder={placeholder}
        className="w-full resize-none rounded-lg border border-stone-200 px-4 py-3 text-sm outline-none focus:border-emerald-400"
      />
    </label>
  );
}
