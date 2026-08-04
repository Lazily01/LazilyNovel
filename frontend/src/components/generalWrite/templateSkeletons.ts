/**
 * 通用写作模板骨架。
 *
 * 当用户选择模板且无草稿时，注入预设 HTML 骨架作为写作起点。
 * essay / short-story 保持空白（自由写作），其余模板提供结构化引导。
 */

const SHORT_DRAMA_SKELETON = `
<h2>第一集 · 标题</h2>
<p><strong>场景一</strong>  内 / 日 / 地点</p>
<p>【人物 A 动作描写】</p>
<p><strong>人物 A</strong>：对白内容。</p>
<p><strong>人物 B</strong>：对白内容。</p>
<p>【转场】</p>
<hr>
<p><strong>场景二</strong>  外 / 夜 / 地点</p>
<p>【动作 / 环境描写】</p>
<p><strong>人物 A</strong>：（内心独白）对白内容。</p>
<hr>
<p><em>— 本集完 —</em></p>
`.trim();

const SCREENPLAY_SKELETON = `
<h1>剧本标题</h1>
<p><strong>编剧</strong>：你的名字</p>
<hr>
<h2>第一幕 · 建置</h2>
<p><strong>场景 1</strong>  内 / 日 / 地点</p>
<p>环境描写，建立氛围。</p>
<p><strong>角色 A</strong>（动作）：对白。</p>
<p><strong>角色 B</strong>：对白。</p>
<hr>
<h2>第二幕 · 对抗</h2>
<p><strong>场景 2</strong>  外 / 夜 / 地点</p>
<p>冲突升级，节奏加快。</p>
<p><strong>角色 A</strong>：对白。</p>
<hr>
<h2>第三幕 · 解决</h2>
<p><strong>场景 3</strong>  内 / 日 / 地点</p>
<p>高潮与收束。</p>
<p><strong>角色 A</strong>：对白。</p>
<p><em>（剧终）</em></p>
`.trim();

const WECHAT_SKELETON = `
<h1>一句钩子标题，让人忍不住点进来</h1>
<p>开头一段话，用故事 / 数据 / 痛点抓住读者。3 秒定生死。</p>
<h2>小标题一：核心观点</h2>
<p>展开论述，配合案例或数据。</p>
<h2>小标题二：深入分析</h2>
<p>第二层递进，给出方法论或转折。</p>
<h2>小标题三：行动建议</h2>
<p>落地建议，让读者觉得"有用"。</p>
<hr>
<p><em>结尾金句 + 引导关注 / 转发。</em></p>
`.trim();

const XHS_SKELETON = `
<p>🔥 <strong>钩子标题（带 emoji，制造好奇心）</strong></p>
<p>—————————————————</p>
<p>💡 第一段：痛点共鸣 / 场景代入</p>
<p>写 2-3 句让读者觉得"这说的就是我"。</p>
<p>—————————————————</p>
<p>✅ 干货段落一</p>
<p>• 要点 1</p>
<p>• 要点 2</p>
<p>• 要点 3</p>
<p>—————————————————</p>
<p>✅ 干货段落二</p>
<p>• 要点 1</p>
<p>• 要点 2</p>
<p>—————————————————</p>
<p>📌 总结 + 号召行动（收藏 / 关注 / 评论）</p>
<p>#话题标签 #话题标签 #话题标签</p>
`.trim();

/**
 * 获取模板对应的 HTML 骨架。
 * 返回 null 表示该模板不提供骨架（自由写作）。
 */
export function getSkeleton(templateKey: string): string | null {
  switch (templateKey) {
    case 'short-drama':
      return SHORT_DRAMA_SKELETON;
    case 'screenplay':
      return SCREENPLAY_SKELETON;
    case 'wechat':
      return WECHAT_SKELETON;
    case 'xhs':
      return XHS_SKELETON;
    default:
      // essay / short-story：自由写作，不给骨架
      return null;
  }
}
