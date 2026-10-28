"""Source-backed item action proposals before independent semantic support."""
import json
from copy import deepcopy
from dataclasses import dataclass,field

from src.extraction.diagnostics import record
from src.extraction.semantic_review import semantic_source_lines
from src.extraction.review_reply_protocol import generate_split_on_truncation, SPLIT_NOTE
from src.infra.llm_client import LlmUsage
from src.models.chapter_fact import ItemEventFact


@dataclass
class ItemReviewResult:
    usage:LlmUsage=field(default_factory=LlmUsage)
    complete:bool=False


async def review_item_facts(fact,body,llm):
    result=ItemReviewResult()
    if not fact.item_events:
        result.complete=True
        return result
    originals=[item.model_dump()for item in fact.item_events]
    lines=semantic_source_lines(body)
    names={c.name for c in [*fact.characters,*fact.local_participants]}
    shape={"type":"object","properties":{"decisions":{"type":"array","items":{
        "type":"object","properties":{"index":{"type":"integer"},"reason":{"type":"string"},
            "items":{"type":"array","items":{"type":"object","properties":{
                **ItemEventFact.model_json_schema()["properties"],"source_line":{"type":"integer"}},
                "required":["item_name","item_type","action","actor","recipient","description","source_line"]}}},
        "required":["index","reason","items"]}}},"required":["decisions"]}
    item_properties = shape['properties']['decisions']['items']['properties']['items']['items']['properties']
    for field in ('actor', 'recipient'):
        item_properties[field]['enum'] = [None, *sorted(names)]
    output={}
    record("item_review.input",fact.item_events)
    try:
        for start in range(0,len(originals),6):
            ids=set(range(start,min(start+6,len(originals))))
            protocol_errors=None
            for attempt in range(2):
                def request_for(subset,*,split=False,note=protocol_errors):
                    scoped=deepcopy(shape)
                    scoped['properties']['decisions']['items']['properties']['index']['enum'] = list(subset)
                    payload={"requested_indices": list(subset),
                        "source_lines":[{"line":i,"text":line}for i,line in enumerate(lines,1)],
                        "actors":sorted(names),"items":[{"index":i,**originals[i]}for i in subset]}
                    if note is not None:
                        payload["protocol_errors"]={"message":SPLIT_NOTE} if split else note
                    return {"system":"逐原index核重要物品实际出现/获得/使用/赠予等及来历、时间、存放处。requested_indices是本批原候选的编号，必须各返回一次，不能从1重编号、不能改成原文行号。items是这些原候选最终保留的完整条目：保留原物品也必须返回其完整items；items=[]表示确实拒绝并删除候选，不是无需修改/保留原条目。保留候选事件范围，不能新增无关实物。A给B：赠予actor=A recipient=B或获得actor=B recipient=null；已持有/带来不代表刚获得。A说这是上次卖血挣的钱，本章只是交给B：只记本章赠予或B获得，过去收入作为description来源限定，不另建本章A获得。拿出已存放物可出现/使用，别推首次取得。记录/台词规则按来源限定，不改客观真理。物件仅在旧录像/照片/回忆/转述里时，description明确保留其来源和原文时间，不能写成当前现场物品；仅写画质或actor=null不足以限定发生层。取出照片实物与照片内物件分开；物件同名不同来源不并。同一物多阶段可拆；无据部分不能夹在description里。名字只用actors，未知null。完整source支持最终整条，再独立审核；不靠常识认定身份/物品内部内容。index全返回一次，items=[]可拒候选。不写凭据。仅输出schema JSON。"+json.dumps(scoped,ensure_ascii=False),
                        "prompt":json.dumps(payload,ensure_ascii=False),"format":scoped,
                        "temperature":0,"max_tokens":8192,"timeout":240}
                raw,usage=await generate_split_on_truncation(llm,request_for,sorted(ids),response_key="decisions")
                for key in ("prompt_tokens","completion_tokens","total_tokens"):
                    setattr(result.usage,key,getattr(result.usage,key)+getattr(usage,key))
                record("item_review.result",raw,attempt=attempt+1)
                entries=raw.get("decisions")if isinstance(raw,dict)else None
                received=[e.get("index")for e in entries if isinstance(e,dict)]if isinstance(entries,list)else[]
                errors=[];batch={}
                if not isinstance(entries,list)or len(received)!=len(entries)or set(received)!=ids or len(received)!=len(set(received)):
                    errors.append({'error': 'each requested index exactly once',
                        'expected_indices': sorted(ids), 'received_indices': received})
                else:
                    for entry in entries:
                        parsed=[]
                        if not isinstance(entry.get("items"),list):errors.append("items array missing");continue
                        for item in entry["items"]:
                            try:
                                candidate=ItemEventFact.model_validate(item)
                                line=item.get("source_line")
                                if type(line)is not int or not 1<=line<=len(lines):raise ValueError("source_line invalid")
                                invalid = [field for field in ('actor', 'recipient')
                                    if getattr(candidate, field) and getattr(candidate, field) not in names]
                                if invalid:
                                    for field in invalid:
                                        errors.append({'index': entry['index'], 'item_name': candidate.item_name,
                                            'field': field, 'provided': getattr(candidate, field),
                                            'allowed': [None, *sorted(names)], 'source_line': line,
                                            'repair': '只选已提供身份ID；来源里的未知人/旧影像匿名人用null，并在description保其出处，不新增当前人物。'})
                                    continue
                                if candidate.action=="获得"and candidate.recipient:raise ValueError("gain actor is receiver; recipient=null")
                                parsed.append(candidate)
                            except (ValueError,TypeError,AttributeError)as error:errors.append(str(error))
                        batch[entry["index"]]=parsed
                if not errors:output.update(batch);break
                record("item_review.protocol_errors",errors=errors)
                if attempt:return result
                protocol_errors=errors
        if [item.model_dump()for item in fact.item_events]!=originals:return result
        fact.item_events=[item for i in range(len(originals))for item in output[i]]
        result.complete=True
    except Exception as error:
        usage=getattr(error,"usage",None)
        if usage:
            for key in ("prompt_tokens","completion_tokens","total_tokens"):setattr(result.usage,key,getattr(result.usage,key)+getattr(usage,key))
        record("item_review.failed",reason=type(error).__name__)
    return result
