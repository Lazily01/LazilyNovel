/** 实验室通用：作品选择下拉。 */
import type { Story } from '../../lib/api/stories';

interface Props {
  stories: Story[];
  value: number | null;
  onChange: (storyId: number) => void;
  disabled?: boolean;
  placeholder?: string;
}

export default function StoryPicker({ stories, value, onChange, disabled, placeholder = '选择一部作品' }: Props) {
  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(Number(e.target.value))}
      disabled={disabled || stories.length === 0}
      className="lab-select"
    >
      <option value="" disabled>
        {stories.length === 0 ? '暂无作品，先去书架导入' : placeholder}
      </option>
      {stories.map((s) => (
        <option key={s.id} value={s.id}>
          {s.title}
          {s.chapter_count != null ? `（${s.chapter_count} 章）` : ''}
        </option>
      ))}
    </select>
  );
}
