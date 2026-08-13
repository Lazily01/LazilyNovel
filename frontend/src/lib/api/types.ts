/** 跨领域共享类型。*/

export interface GraphCharacter {
  uuid: string;
  name: string;
  labels: string[];
  summary: string;
  attributes?: Record<string, string>;
}
