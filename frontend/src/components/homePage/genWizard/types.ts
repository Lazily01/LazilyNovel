/** AI 写作向导的类型定义（一句话建书）。 */

export interface WizardBible {
  platform?: string;
  word_count?: number;
  /** 开书预览中的完整故事总览，保留在故事圣经里供后续规划/复盘使用。 */
  full_story?: string;
  mainline?: {
    opening?: string;
    midpoint?: string;
    ending?: string;
  };
  protagonist?: {
    name?: string;
    /** 访谈里的身份描述（如：夜班急诊科医生） */
    identity?: string;
    personality?: string;
    motivation?: string;
    starting_state?: string;
    arc?: string;
    fear?: string;
    desire?: string;
    drive?: string;
    speech?: string;
    mannerism?: string;
    senses?: string;
    /** 访谈里确定的代价 */
    cost?: string;
    /** 作者明确使用的主角人称：他/她 */
    pronoun?: string;
  };
  core_conflict?: string;
  world_rules?: string[];
  supporting_cast?: {
    name?: string;
    role?: string;
    function?: string;
    contempt?: string;
    desire?: string;
    fear?: string;
    drive?: string;
    speech?: string;
    mannerism?: string;
    senses?: string;
  }[];
  emotion_agents?: { name?: string; feedback?: string; habit?: string }[];
  /** 建书访谈原始四项，保留作者措辞，后续规划/写章可回查。 */
  interview?: Record<string, string>;
  foreshadowing_plan?: {
    seed?: string;
    setup_chapter?: number;
    payoff?: string;
    payoff_chapter?: number;
    scope?: 'story' | 'volume' | 'stage' | 'short' | 'long';
    status?: 'planned' | 'pending' | 'active' | 'dormant' | 'resolved' | 'dropped';
    owner?: string;
    owner_character_id?: string;
    echo_chapters?: number[];
  }[];
}

export interface WizardOutline {
  title: string;
  style_note: string;
  premise: string;
  bible?: WizardBible;
  outline: {
    volume: string;
    goal?: string;
    opponents?: string;
    cost?: string;
    climax?: string;
    next_entry?: string;
    chapters: { name: string; summary: string }[];
  }[];
}
