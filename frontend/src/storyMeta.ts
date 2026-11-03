// 故事元数据字典：题材 / 情节 / 情绪 / 时空。
// 各页面（创建弹窗、编辑器顶栏、故事详情）共用，避免重复硬编码。

export const PERSPECTIVE_OPTIONS = [
  { value: 'first', label: '第一人称' },
  { value: 'third', label: '第三人称' },
] as const;

export const AUDIENCE_OPTIONS = [
  { value: 'female', label: '女频' },
  { value: 'male', label: '男频' },
  { value: 'all', label: '全频' },
] as const;

export const LENGTH_OPTIONS = [
  { value: 'long', label: '长篇' },
  { value: 'medium', label: '中篇' },
  { value: 'short', label: '短篇' },
  { value: 'script', label: '短剧' },
] as const;

export const GENRES = [
  '言情', '现实情感', '悬疑', '惊悚', '科幻', '武侠',
  '脑洞', '太空歌剧', '赛博朋克', '游戏', '仙侠',
  '历史', '玄幻', '奇幻', '都市', '军事', '电竞',
  '体育', '现实', '诸天无限', '快穿',
];

export const PLOTS = [
  '权谋', '出轨', '婚姻', '家庭', '校园', '职场', '娱乐圈',
  '重生', '穿越', '犯罪', '丧尸', '探险',
  '宫斗宅斗', '克苏鲁', '系统', '规则怪谈', '团宠', '囤物资',
  '先婚后爱', '追妻火葬场', '破镜重圆',
  '争霸', '超能力/异能', '玄学风水', '种田', '直播', '萌宝',
  '美食', '鉴宝', '聊天群', '卡牌', '弹幕',
  '听心声', '读心术', '倒计时文学',
];

export const MOODS = [
  '纯爱', 'HE', 'BE', '甜宠', '虐恋', '暗恋', '先虐后甜',
  '沙雕', '爽文', '复仇', '反转', '逆袭',
  '励志', '烧脑', '热血', '求生', '打脸', '多视角反转',
  '治愈', '反套路', '搞笑吐槽', '无CP', '迪化',
];

export const ERAS = [
  '古代', '现代', '未来', '架空', '民国',
  '五零年代', '六零年代', '七零年代', '八零年代', '兽世',
];

export const META_LIMITS = {
  genre: 1,
  plots: 3,
  moods: 3,
  era: 1,
} as const;

/** 把字段值（first/third、female/male/all 等）转成中文短标签，用于顶栏小标签展示 */
export function metaLabel(field: 'perspective' | 'audience' | 'length_type', value?: string): string {
  if (!value) return '';
  if (field === 'perspective') return PERSPECTIVE_OPTIONS.find((o) => o.value === value)?.label ?? '';
  if (field === 'audience') return AUDIENCE_OPTIONS.find((o) => o.value === value)?.label ?? '';
  if (field === 'length_type') return LENGTH_OPTIONS.find((o) => o.value === value)?.label ?? '';
  return '';
}
