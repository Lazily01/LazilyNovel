/** 实验室通用：作品选择器（卡片式，封面 + 信息 + 选中态）。 */
import { BookOpen, Check } from 'lucide-react';
import { mangaImageUrl } from '../../lib/api/manga';
import type { Story } from '../../lib/api/stories';

interface Props {
  stories: Story[];
  value: number | null;
  onChange: (storyId: number) => void;
  disabled?: boolean;
  placeholder?: string;
  className?: string;
}

export default function StoryPicker({ stories, value, onChange, disabled, className }: Props) {
  if (stories.length === 0) {
    return <div className="lab-picker-empty">还没有作品，先去书架导入一部小说</div>;
  }

  return (
    <div className={`lab-picker${className ? ` ${className}` : ''}`}>
      {stories.map((s) => {
        const active = value === s.id;
        return (
          <button
            key={s.id}
            type="button"
            disabled={disabled}
            onClick={() => onChange(s.id)}
            className={`lab-pick-card${active ? ' on' : ''}${disabled ? ' off' : ''}`}
          >
            <div className="lab-pick-cover">
              {s.cover_image ? (
                <img src={mangaImageUrl(s.cover_image)} alt="" loading="lazy" decoding="async" />
              ) : (
                <BookOpen size={22} strokeWidth={1.5} />
              )}
              {active && (
                <span className="lab-pick-check">
                  <Check size={12} strokeWidth={3} />
                </span>
              )}
            </div>
            <div className="lab-pick-info">
              <div className="lab-pick-title">{s.title}</div>
              <div className="lab-pick-meta">
                {s.chapter_count != null && <span>{s.chapter_count} 章</span>}
                {s.total_words != null && <span>{Math.round(s.total_words / 1000)}k 字</span>}
              </div>
              {s.description && <div className="lab-pick-desc">{s.description}</div>}
            </div>
          </button>
        );
      })}
    </div>
  );
}
