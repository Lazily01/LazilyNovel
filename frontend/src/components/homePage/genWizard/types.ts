/** AI 写作向导的类型定义（一句话建书）。 */

export interface WizardBible {
  platform?: string;
  word_count?: number;
  protagonist?: {
    name?: string;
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
  };
  core_conflict?: string;
  world_rules?: string[];
  supporting_cast?: { name?: string; role?: string; function?: string; contempt?: string }[];
  emotion_agents?: { name?: string; feedback?: string; habit?: string }[];
  foreshadowing_plan?: {
    seed?: string;
    setup_chapter?: number;
    payoff?: string;
    payoff_chapter?: number;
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
