import { describe, expect, it } from 'vitest';
import { parseIdeas } from '../StoryIdeaInput';

describe('StoryIdeaInput 清洗', () => {
  it('剥离 </br>、<br> HTML 标签残渣与「完整构想。」前缀', () => {
    const ideas = parseIdeas(
      '1. 【血缘陷阱】完整构想。法医周岚发现银牌密码。</br></br>\n2. 【记忆移植】完整构想：陈默找到脑片真相。</br>\n3. 【双生替罪】完整构想。赵雪发现指甲指纹。',
      3,
    );
    expect(ideas.map(i => i.label)).toEqual(['血缘陷阱', '记忆移植', '双生替罪']);
    expect(ideas.every(i => !i.idea.includes('br') && !i.idea.includes('完整构想'))).toBe(true);
    expect(ideas[0].idea).toBe('法医周岚发现银牌密码。');
  });
});
