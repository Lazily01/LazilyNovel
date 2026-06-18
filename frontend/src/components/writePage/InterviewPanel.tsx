/**
 * 角色访谈面板：选择角色 → 提问 → LLM 扮演角色回答。
 *
 * 帮助作者理解角色动机、发现剧情漏洞。
 */
import { useState } from 'react';
import { Loader2, MessageCircle, Send } from 'lucide-react';
import { toast } from 'sonner';
import { interviewCharacter } from '../../lib/api/stories';

interface Props {
  storyId: number;
  characterName?: string;
  chapterContent?: string;
}

export default function InterviewPanel({ storyId, characterName, chapterContent: _chapterContent }: Props) {
  const [selectedCharacter, setSelectedCharacter] = useState(characterName || '');
  const [question, setQuestion] = useState('');
  const [history, setHistory] = useState<{ question: string; answer: string }[]>([]);
  const [loading, setLoading] = useState(false);

  const handleAsk = async () => {
    if (!selectedCharacter.trim() || !question.trim()) return;
    setLoading(true);
    try {
      // 构建聊天历史（让角色记住之前说过的话）
      const chatHistory = history.flatMap((item) => [
        { role: 'user' as const, content: `记者问：${item.question}` },
        { role: 'assistant' as const, content: item.answer },
      ]);
      const result = await interviewCharacter(storyId, selectedCharacter.trim(), question.trim(), chatHistory);
      setHistory((prev) => [...prev, { question: question.trim(), answer: result.answer }]);
      setQuestion('');
    } catch (err) {
      toast.error('访谈失败', { description: err instanceof Error ? err.message : '请稍后重试' });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex flex-col h-full">
      {/* 角色选择 */}
      <div className="flex items-center gap-2">
        <input
          value={selectedCharacter}
          onChange={(e) => setSelectedCharacter(e.target.value)}
          placeholder="角色名"
          className="flex-1 h-9 rounded-lg border border-stone-200 px-3 text-sm focus:outline-none focus:ring-2 focus:ring-violet-300"
        />
      </div>

      {/* 对话历史 */}
      <div className="flex-1 overflow-y-auto mt-3 space-y-3 min-h-0">
        {history.map((item, i) => (
          <div key={i} className="space-y-2">
            <div className="flex justify-end">
              <div className="rounded-2xl rounded-tr-sm bg-violet-500 text-white px-3 py-2 text-sm max-w-[85%]">
                {item.question}
              </div>
            </div>
            <div className="flex justify-start">
              <div className="rounded-2xl rounded-tl-sm bg-stone-100 text-stone-800 px-3 py-2 text-sm max-w-[85%] whitespace-pre-wrap">
                <span className="text-violet-600 font-medium">{selectedCharacter}：</span>
                {item.answer}
              </div>
            </div>
          </div>
        ))}
        {history.length === 0 && !loading && (
          <div className="flex flex-col items-center justify-center text-stone-400 py-8">
            <MessageCircle size={32} strokeWidth={1.2} />
            <p className="mt-2 text-sm">输入角色名和问题</p>
            <p className="text-xs mt-1">AI 会扮演角色回答</p>
          </div>
        )}
      </div>

      {/* 输入框 */}
      <div className="flex items-center gap-2 mt-2 pt-2 border-t border-stone-100">
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && !e.shiftKey && handleAsk()}
          placeholder={selectedCharacter ? `向 ${selectedCharacter} 提问...` : '先输入角色名'}
          className="flex-1 h-9 rounded-lg border border-stone-200 px-3 text-sm focus:outline-none focus:ring-2 focus:ring-violet-300"
          disabled={loading}
        />
        <button
          type="button"
          onClick={handleAsk}
          disabled={loading || !selectedCharacter.trim() || !question.trim()}
          className="h-9 w-9 rounded-lg bg-violet-500 text-white flex items-center justify-center hover:bg-violet-600 disabled:bg-stone-300 transition"
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
        </button>
      </div>
    </div>
  );
}
