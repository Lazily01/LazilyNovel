"""Recall a source-backed main condition without retaining action-filled summaries."""
import json
from dataclasses import dataclass,field

from src.extraction.diagnostics import record
from src.extraction.semantic_review import semantic_source_lines, _state_contains_estimated_future
from src.extraction.review_reply_protocol import generate_split_on_truncation, SPLIT_NOTE
from src.infra.llm_client import LlmUsage


@dataclass
class StateReviewResult:
    usage:LlmUsage=field(default_factory=LlmUsage)
    complete:bool=False


async def review_character_states(fact,body,llm):
    result=StateReviewResult()
    present=set(fact.present_characters or [])
    people=[c for c in [*fact.characters,*fact.local_participants]if c.name in present]
    if not people:
        result.complete=True;return result
    lines=semantic_source_lines(body)
    schema={"type":"object","properties":{"states":{"type":"array","items":{"type":"object","properties":{
        "name":{"type":"string"},"value":{"type":["string","null"]},"source_line":{"type":["integer","null"]},
        "category":{"type":"string","enum":["persistent_state","appearance","none"]},"reason":{"type":"string"}},
        "required":["name","value","source_line","category","reason"]}}},"required":["states"]}
    output={}
    record("state_recall.input",people)
    try:
        for start in range(0,len(people),12):
            selected=people[start:start+12];names={c.name for c in selected}
            protocol_errors=None
            for attempt in range(2):
                def request_for(subset,*,split=False,note=protocol_errors):
                    payload={"source_lines":[{"line":i,"text":s}for i,s in enumerate(lines,1)],
                        "characters":[{"name":c.name,"attendance_evidence":c.presence_evidence,
                            "literal_occurrences":[{"line":i,"text":s}for i,s in enumerate(lines,1)
                                if any(label.split('（第')[0] in s for label in [c.name, *(c.new_aliases or [])])],
                            "prior_candidate":c.appearance}for c in subset]}
                    if note is not None:
                        payload["protocol_errors"]={"message":SPLIT_NOTE} if split else note
                    return {"system":"只从完整本章召回每个实际人物章末一项主要持续处境，如仍有毒/尚虚弱/伤未愈/恢复或羁押，不是现在做什么。没有持续处境才可选一项外貌；有虚弱/残毒不能被脸色白替代。只选当前已成立的病伤/耗尽等状态，不把三天内怕是恢复不了等人物对未来的估计并入状态。未来估计有据也不等于已确认限制；原文已生效禁足三日等确定处境可以保留。没有则none/value=null/source_line=null。优先保仍有病伤和实际解除状态，不能因旧摘要混动作就漏掉真实处境。值可为原文逐字短片段或准确的一项简短状态概括；source_line必须指向直接支持它的原文，服务端复制整行作证据，稍后另行独立复核概括的主体和含义。不能把处境加医嘱/计划/动作打包；如元气大伤，睡过去就好只选元气大伤；剩下的毒，还在就是未清毒。不要填睡过去就好等建议。无需含姓名，归属全文证明，用现有name。literal_occurrences仅定位名字出现处，不是全部证据也不证明状态归属；逐人检查其后文、代词主体及章末变化。医生说出的诊断默认是所诊治患者的状态，不能因为说话者姓名在句中就给医生。人物说自己有多虚或觉得自己虚弱是本人状态，不能忽略后文自我状态而选其此前替患者说的诊断。匿名患者的毒不能写医生；已睡沉可睡着，呼吸平稳/睡过去就好不能已睡。短动作/持物/位置、性格/正常喘气不是持续处境。早先状态后改变用最后来源，走路不证伤好，无据不补痊愈。每name一次，不新增或串两个状态。重新查全文，稍后独立支持审核。输出schema JSON。"+json.dumps(schema,ensure_ascii=False),
                        "prompt":json.dumps(payload,ensure_ascii=False),"format":schema,
                        "temperature":0,"max_tokens":4096,"timeout":240}
                raw,usage=await generate_split_on_truncation(llm,request_for,selected,response_key="states")
                for key in ("prompt_tokens","completion_tokens","total_tokens"):setattr(result.usage,key,getattr(result.usage,key)+getattr(usage,key))
                record("state_recall.result",raw,attempt=attempt+1)
                entries=raw.get('states')if isinstance(raw,dict)else None
                ids=[e.get('name')for e in entries if isinstance(e,dict)]if isinstance(entries,list)else[]
                errors=[];batch={}
                if not isinstance(entries,list)or len(ids)!=len(entries)or set(ids)!=names or len(ids)!=len(set(ids)):errors.append('each requested name once')
                else:
                    for entry in entries:
                        category,value,line=entry.get('category'),entry.get('value'),entry.get('source_line')
                        if category=='none'and value in(None,'')and line is None:batch[entry['name']]=(None,'');continue
                        if category not in ('persistent_state','appearance')or not isinstance(value,str)or not value.strip()or type(line)is not int or not 1<=line<=len(lines):errors.append({'name':entry['name'],'error':'invalid_category_or_source','source_line':line,'value':value})
                        elif _state_contains_estimated_future(value, lines[line-1]):
                            errors.append({'name': entry['name'], 'error': 'future_estimate_is_not_current_condition',
                                'value': value, 'source': lines[line-1],
                                'repair': '不要仅删怕是等限定词；移除整个未来期限，只提出原文明示当前仍成立的一项状态；不能自造恢复时间。'})
                        else:batch[entry['name']]=(value,lines[line-1])
                if not errors:output.update(batch);break
                record('state_recall.protocol_errors',errors=errors)
                if attempt:return result
                protocol_errors=errors
        for person in people:
            person.appearance,person.appearance_evidence=output[person.name]
            person.appearance_frame='current'if person.appearance else 'unknown'
        result.complete=True
    except Exception as error:
        usage=getattr(error,'usage',None)
        if usage:
            for key in ('prompt_tokens','completion_tokens','total_tokens'):setattr(result.usage,key,getattr(result.usage,key)+getattr(usage,key))
        record('state_recall.failed',reason=type(error).__name__)
    return result
