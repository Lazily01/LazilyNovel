import { useAssistantStore } from './assistantStore';
import { ChapterPlanCard } from './ChapterPlan';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight, BookOpen, Check, ChevronRight, Download, GitBranch, Globe2, ListTree,
  NotebookPen, Pencil, Search, Settings, SlidersHorizontal, Undo2, Users, Waypoints, X,
} from 'lucide-react';
import { toast } from 'sonner';
import AppModal from '../shared/AppModal';
import { PandaBlink } from '../shared/PandaCompanion';
import { saveBlueprint, type Blueprint, type ChapterState } from '../../lib/api/blueprint';
import type { StoryBible } from '../../lib/api/stories';
import { errorMessage } from '../../lib/errors';
import { fields, readPlan, revealCheck, storyOf } from './outlineDesk';
import OutlineRevision from './OutlineRevision';
import './outline-workspace.css';

const tabs = [
  ['接下来', NotebookPen], ['故事总览', BookOpen], ['章节大纲', ListTree],
  ['人物', Users], ['伏笔', Waypoints], ['设定', SlidersHorizontal],
] as const;
const topics = ['主线', '世界规则', '能力', '禁止事项', '写作纪律'];
const label: Record<string,string> = { protagonist:'主角', supporting:'配角', antagonist:'反派', emotion_agent:'情绪代理人' };
const lengths: Record<string,string> = {long:'长篇',medium:'中篇',short:'短篇',script:'短剧'};
const statuses = { pending:'待回收', resolved:'已回收', dropped:'已搁置' };
type Edit = { label:string; value:string; apply:(draft:Blueprint, text:string)=>void; remove?:(draft:Blueprint)=>void };
type Props = {
  startChapter?:number;
  storyId:number;
  title:string;
  totalWords:number;
  bp:Blueprint;
  bible:StoryBible | null;
  states?:ChapterState[];
  onChange:(plan: Blueprint)=>void;
  onGoChapter?:(n:number)=>void;
  onClose:()=>void;
  onOpenWorld:()=>void;
  onClassic:(key:'progress'|'acts'|'beats'|'characters'|'premise')=>void;
};

function Row({name,value}:{name:string;value?:string}) {
  return value ? <div className="data-row"><b>{name}</b><span>{value}</span></div> : null;
}

export default function OutlineWorkspace({startChapter,storyId,title,bp,bible,totalWords,states,onChange,onClose,onGoChapter,onClassic,onOpenWorld}:Props) {
  const plan = useMemo(()=>readPlan(bp,states),[bp,states]);
  const { next, cap, written, drafts, planned, rows, list, atEnd } = plan;
  const [tab,setTab] = useState(startChapter ? 2 : 0);
  const [selected,setSelected] = useState(startChapter ?? next);
  const [person,setPerson] = useState(0);
  const [filter,setFilter] = useState(0);
  const [section,setSection] = useState(0);
  const [full,setFull] = useState(false);
  const [query,setQuery] = useState<string|null>(null);
  const [edit,setEdit] = useState<Edit>();
  const [mode,setMode] = useState<'manual'|'ai'>();
  const [undo,setUndo] = useState<Blueprint>();
  const [saving,setSaving] = useState(false);
  const [clueId,setClueId] = useState<number>();
  const screen = useRef<HTMLDivElement>(null);
  const current = rows.get(selected);
  const previous = rows.get(selected-1);
  const locked = plan.locked(selected);
  const isDraft = current?.state === 'draft';
  const chars = bp.characters_state ?? [];
  const clues = bp.foreshadowing ?? [];
  const openClues = clues.filter(f=>f.status!=='resolved' && f.status!=='dropped');
  const constraints = bp.progress?.forbidden ?? [];
  const story = bp.full_story || bible?.full_story || bible?.creation_contract?.full_story || '';
  const unit = bp.length_type==='script'?'集':'章';
  const num = (n:number) => '第 '+n+' '+unit;
  const titleOf = (n:number) => rows.get(n)?.name || '待规划';
  const nameOf = (i:number) => chars[i]?.name || '未命名';
  const roleOf = (i:number) => label[chars[i]?.role || ''] || chars[i]?.role || '人物';
  const profile = bible?.creation_contract?.characters?.find(p=>p.name===chars[person]?.name)?.profile;
  const related = clues.filter(f=>f.setup_chapter===selected || f.payoff_chapter===selected || f.echo_chapters?.includes(selected));
  const chapterText = storyOf(current);
  const nearby = chars.map((p,i)=>({p,i})).filter(({p})=>p.name && [p.name,...p.aliases||[]].some(n=>n&&chapterText.includes(n)));
  const rules = [bp.mysteries, bp.rules, bp.ability_state, constraints, bp.discipline] as const;
  const move = (target:number, index?:number) => {
    setQuery(null);
    setTab(target);
    setSection(target===5 ? index ?? 0 : 0);
    if (target===1) setFull(false);
    if (target===0 || target===2) setSelected(index ?? next);
    if (target===3) setPerson(index ?? 0);
    setClueId(target===4 ? index : undefined);
    setFilter(0);
    if (screen.current) screen.current.scrollTop=0;
  };
  useEffect(()=>{
    if (clueId!=null) screen.current?.querySelector('[data-clue="'+clueId+'"]')?.scrollIntoView?.({block:'nearest'});
  },[clueId,tab]);
  useEffect(()=>{
    if (tab===0 || tab===2) screen.current?.querySelector('.pick.on')?.scrollIntoView?.({block:'nearest'});
  },[selected,tab]);
  useEffect(()=>{
    const key = (ev:KeyboardEvent)=>{
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase()==='k' && !edit && !mode) {
        ev.preventDefault();
        setQuery('');
      }
    };
    window.addEventListener('keydown',key);
    return ()=>window.removeEventListener('keydown',key);
  },[edit,mode]);

  const save = async (candidate:Blueprint, restoring=false) => {
    if (saving || bp.version == null) return false;
    setSaving(true);
    try {
      const result = await saveBlueprint(storyId,candidate,bp.version,true);
      if (result.version==null) throw new Error('保存未返回版本，请重新打开大纲核对');
      setUndo(restoring?undefined:bp);
      onChange({...candidate,version:result.version});
      useAssistantStore.getState().bumpBlueprintRevision();
      toast.success(restoring?'已撤销上次大纲修改':'大纲已保存，正文未改动');
      return true;
    } catch (err) {
      toast.error(errorMessage(err,'保存失败，请重试'));
      return false;
    } finally {setSaving(false);}
  };
  const change = (modify:(target:Blueprint)=>void) => {
    const copy=structuredClone(bp);
    modify(copy);
    return save(copy);
  };
  const download = () => {
    const text = ['《'+title+'》',story,bp.premise,'章节大纲',
      ...list.filter(c=>c.name||storyOf(c)).map(c=>num(c.number)+' '+(c.name||'')+'\n'+storyOf(c)),
      '人物',...chars.map(p=>[p.name,p.role,p.state].filter(Boolean).join(' ')),
      '伏笔',...clues.map(f=>[f.seed,f.payoff,f.payoff_chapter ? num(f.payoff_chapter) : '待定'].join(' ')),
      '设定',...bp.rules||[],...constraints,...bp.discipline||[]].filter(Boolean).join('\n\n');
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
    a.download=title+'-创作大纲.txt';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  const segment=(items:string[],active:number,choose:(index:number)=>void)=>
    <div className="seg">{items.map((v,i)=><button key={v} className={active===i?'on':''}
      aria-pressed={active===i} onClick={()=>choose(i)}>{v}</button>)}</div>;
  const personButton=(i:number)=><button key={i} className={'person '+(tab===3&&person===i?'on':'')} onClick={()=>move(3,i)}>
    <span className={'avatar t'+(i%4)}>{nameOf(i).slice(0,1)}</span>
    <span className="info"><b>{nameOf(i)}</b><small>{roleOf(i)}</small></span><ChevronRight size={15}/>
  </button>;
  const clueLink=(f:typeof clues[number])=><button className="needle" key={clues.indexOf(f)} onClick={()=>move(4,clues.indexOf(f))}>
    {f.seed}<ChevronRight size={14}/></button>;
  const chapterList=<aside className="left">
    <div className="label"><h2>{title}</h2><div className="hint">已写 {written}{cap?' / '+cap:''} {unit}{drafts > 0 && ` · 草稿 ${drafts} ${unit}`} · 已规划 {planned} {unit}</div></div>
    <div className="progress"><i className="filled" style={{flex:written}}/><i style={{flex:Math.max(0,(cap||planned||1)-written)}}/></div>
    {list.map(c=><div key={c.number}>
      {c.number===next&&!atEnd&&<div className="barrier">从这里续写</div>}
      <button className={'pick '+(selected===c.number?'on':'')} title={'第'+c.number+unit+' '+titleOf(c.number)}
        aria-pressed={selected===c.number} onClick={()=>{setSelected(c.number);screen.current?.querySelector(".paper")?.scrollTo?.(0,0);}}>
        <span>{String(c.number).padStart(2,'0')}</span><strong>{titleOf(c.number)}</strong>
        <small>{c.state==='draft'?'草稿':plan.locked(c.number)?<Check size={14}/>:storyOf(c)?'待写':'待补'}</small>
      </button>
    </div>)}
  </aside>;
  const chapterBody=<div className="paper">
    <div className="row"><span className="kicker">{isDraft?'草稿 · 已保留原文':current?.words?current.words.toLocaleString()+' 字 · 已写':locked?'前文章纲':chapterText?'待写章纲':'待补章纲'}</span>
      {tab===0?<button className="link" onClick={()=>move(2,selected)}>全部章纲 <ChevronRight size={14}/></button>:
        <button className="link" onClick={()=>onClassic('progress')}>章节设计卡 <ChevronRight size={14}/></button>}</div>
    <h2>{num(selected)} {titleOf(selected)}</h2>
    {storyOf(previous)&&<details className="context"><summary>接上章</summary>{storyOf(previous)}</details>}
    <div className="row"><h4>{locked?'原章纲':'这一章写什么'}</h4>
      {!locked&&<button className="link" onClick={()=>setMode('manual')}><Pencil size={14}/>{chapterText?'修改章纲':'补写章纲'}</button>}
    </div>
    <p className="synopsis">{chapterText||'还没有本章计划，可以手动补写或试改后续走向。'}</p>
    {unit==='章'&&<ChapterPlanCard key={selected} storyId={storyId} chapterNumber={selected} onClose={onClose}/>}
    {fields.some(([k])=>current?.[k])&&<details className="plan-more"><summary>章节设计要点</summary>
      {fields.map(([k,l])=><Row key={k} name={l} value={current?.[k]}/>)}
    </details>}
    {atEnd&&<p className="hint">已写满目标 {cap} {unit}，是否续写由你决定</p>}
    <div className="bottom">
      {onGoChapter && (current?.words || selected===next&&!atEnd) ?
        <button className="ghost" onClick={()=>{onGoChapter(selected);onClose();}}>{isDraft?'查看草稿':current?.words?'查看正文':'去写作页写'+num(selected)}</button>:null}
      {!locked&&<button className="primary" onClick={()=>setMode('ai')}><GitBranch size={15}/>试改后续走向</button>}
      {locked&&!atEnd&&selected!==next&&<button className="primary" onClick={()=>move(0)}>回到待写章节</button>}
    </div>
  </div>;
  const check = revealCheck(plan, selected, constraints, chars.flatMap(p => [p.name || '', ...p.aliases || [], p.name?.slice(-2) || '']));
  const checks=<aside className="right">
    <section><div className="row"><h3>写前核对</h3><button className="plain" onClick={()=>move(5,3)}>约束 <ChevronRight size={14}/></button></div>
      {constraints.length||bp.drifts?.length?<div className="notice">
        {bp.drifts?.slice(0,2).map((v,i)=><p key={i}>{v.rule} · {v.actual}</p>)}
        {check ? <>
          <strong className="kicker">{check.key} · 揭晓时间待核对</strong>
          <p>{check.rule}</p>
          <p>{num(check.earlier.number)}章纲 · {storyOf(check.earlier).slice(0,120)}</p>
          <button className="link" onClick={()=>move(0,check.earlier.number)}>对照{num(check.earlier.number)} <ArrowRight size={13}/></button>
        </> : constraints.slice(0,2).map(v=><p key={v}>{v}</p>)}
      </div>:<p>没有额外限制。可在设定中补充本章需要避开的内容。</p>}
    </section>
    <section><h3>本章伏笔</h3>{related.length?related.map(clueLink):<p>暂无关联伏笔。</p>}</section>
    <section><div className="row"><h3>相关人物</h3><button className="plain" onClick={()=>move(3)}>全部 <ChevronRight size={14}/></button></div>
      {nearby.length ? nearby.map(({i})=>personButton(i)):<p>章纲中未匹配到人物。</p>}</section>
  </aside>;
  const overview=<div className="split">
    <article>
      <section className="hero">
        <img className="art" alt="" src={bp.spec?.genre==='都市'?'/assets/outline-city.svg':'/assets/outline-hills.svg'}/>
        <div className="tagline">{[bp.spec?.genre,lengths[bp.length_type || ''],bp.spec?.pov].filter(Boolean).join(' · ')}</div>
        <h1 className={title.length>8?'long':''}>{title}</h1>
        <p>{bp.spec?.core_experience || bp.premise || bible?.premise}</p>
      </section>
      <div className="topic row">
        <h2>{full?'完整故事':'故事脉络'}</h2>
        <div className="row">{segment(['分段','全文'],full?1:0,i=>setFull(!!i))}
          {full&&<button className="link" onClick={()=>setEdit({label:'编辑完整故事',value:story,apply:(d:Blueprint,t:string)=>{d.full_story=t;}})}>编辑</button>}</div>
      </div>
      {full?<div className="prose">{story?story.split(/\n+|(?<=。)(?=[^。]{1,20}(?:天|夜|后|时)，)/).map((v,i)=><p key={i}>{v}</p>):'还没有完整故事。'}</div>:
        list.filter(c=>storyOf(c)).map(c=><section key={c.number} className="leaf">
          <span className="num">{String(c.number).padStart(2,'0')}</span>
          <div><div className="row"><h3>{titleOf(c.number)}</h3><button className="link" onClick={()=>move(2,c.number)}>{num(c.number)} <ChevronRight size={14}/></button></div>
            <p>{storyOf(c)}</p></div>
        </section>)}
      {!full&&!planned&&<p className="hint">尚无章纲，请到「接下来」补写。</p>}
    </article>
    <aside><section>
      <div className="row"><h3>写作进度</h3><small>{totalWords.toLocaleString()} 字</small></div>
      <div className="numbers"><b>{written}</b> {cap?' / '+cap:''} {unit}<small>已规划 {planned} {unit}</small></div>
      {!atEnd&&<div className="next"><span className="kicker">下一{unit}</span><h3>{num(next)} {titleOf(next)}</h3>
        <p>{storyOf(rows.get(next))}</p><button className="link" onClick={()=>move(0)}>查看章纲 <ArrowRight size={14}/></button></div>}
    </section>
    <section><div className="row"><h3>主要人物</h3><button className="plain" onClick={()=>move(3)}>全部 {chars.length} 人</button></div>
      {chars.slice(0,3).map((_,i)=>personButton(i))}</section>
    <section><div className="row"><h3>待回收伏笔</h3><button className="plain" onClick={()=>move(4)}>{openClues.length} 条</button></div>
      {openClues.slice(0,3).map(clueLink)}</section></aside>
  </div>;

  const characters=<div className="sub">
    <div className="row"><h2>人物档案 <small>{chars.length} 人</small></h2>
      <button className="link" onClick={onOpenWorld}><Globe2 size={15}/>世界观</button></div>
    {chars.length?<div className="pair">
      <div>{chars.map((_,i)=>personButton(i))}</div>
      <section className="detail">
        <div className="row"><h2>{nameOf(person)}</h2>
          <button className="ghost" onClick={()=>setEdit({label:'编辑人物状态',value:chars[person].state||'',
            apply:(d:Blueprint,t:string)=>{d.characters_state![person].state=t;}})}><Pencil size={14}/>编辑状态</button>
        </div>
        <Row name="身份" value={roleOf(person)}/><Row name="当前状态" value={chars[person].state}/>
        {[['性格','personality'],['动机','motivation'],['想要','desire'],['顾虑','fear'],['内心矛盾','inner_conflict'],
          ['说话方式','speech'],['习惯','mannerism'],['人物弧光','arc']].map(([l,k])=><Row key={k} name={l} value={profile?.[k]}/>)}
        {clues.filter(c=>c.owner&&nameOf(person).includes(c.owner)||c.seed?.includes(nameOf(person))).map(clueLink)}
      </section>
    </div>:<button className="ghost" onClick={()=>onClassic('characters')}>查看完整人物资料</button>}
  </div>;

  const threads=<div className="sub">
    <div className="row"><h2>伏笔线索 <small>共 {clues.length} 条</small></h2>
      {segment(['全部','待回收','已回收','已搁置'],filter,i=>{setFilter(i);setClueId(undefined);})}</div>
    {!clues.length&&<p className="hint">大纲里还没有伏笔。</p>}
    {clues.map((f,i)=>{
      const status = f.status==='resolved'||f.status==='dropped'?f.status:'pending';
      if(filter && status!==Object.keys(statuses)[filter-1]) return null;
      const owner=chars.findIndex(p=>f.owner && p.name?.includes(f.owner));
      const markers = [['埋设',f.setup_chapter],...(f.echo_chapters??[]).map(n=>['呼应',n]),['回收',f.payoff_chapter]] as const;
      return <section className={'piece '+(i===clueId?'lit':'')} key={i} data-clue={i}>
        <div className="row"><h3>{f.seed}</h3>
          <select aria-label={'伏笔状态 '+f.seed} disabled={saving} value={status}
            onChange={ev=>{const value=ev.target.value as keyof typeof statuses;void change(d=>{d.foreshadowing![i].status=value;});}}>
            {Object.entries(statuses).map(([k,v])=><option key={k} value={k}>{v}</option>)}
          </select></div>
        <div className="foot">
          {owner>=0&&<button onClick={()=>move(3,owner)}><Users size={13}/>{f.owner}</button>}
          {markers.map(([t,n],j)=>typeof n==='number'&&n>0?
            <button key={j} disabled={!rows.has(n)} onClick={()=>move(2,n)}>{t} · {num(n)}</button>:null)}
        </div>
        <p>{f.payoff || '回收方式待定'}</p>
      </section>;
    })}
  </div>;

  const settingKey = (['mysteries','rules','ability_state','forbidden','discipline'] as const)[section];
  const note = (i?:number) => {
    const old=i==null?undefined:rules[section]?.[i];
    setEdit({
      label:(old?'编辑':'新增')+(section?topics[section]:'长线谜团'),
      value: typeof old==='string'?old:old?.ability||'',
      apply:(d:Blueprint,t:string)=>{
        if(settingKey==='ability_state'){
          const items=d.ability_state??=[];
          if(i==null) items.push({ability:t}); else items[i].ability=t;
        } else {
          const items=settingKey==='forbidden'?((d.progress??={}).forbidden??=[]):(d[settingKey]??=[]);
          if(i==null) items.push(t); else items[i]=t;
        }
      },
      remove:i==null?undefined:d=>{(settingKey==='forbidden'?d.progress?.forbidden:d[settingKey])?.splice(i,1);},
    });
  };
  const settings=<div className="sub">
    <div className="row"><h2>故事设定</h2><button className="ghost" onClick={onOpenWorld}><Globe2 size={15}/>世界观</button></div>
    <div className="pair"><div>{topics.map((t,i)=><button key={i} className={'pick '+(section===i?'on':'')} onClick={()=>setSection(i)}>{t}</button>)}</div>
    <section className="detail">
      {section===0&&<>
        <div className="row"><h3>故事主线</h3><button className="ghost" onClick={()=>setEdit({label:'编辑主线',value:bp.premise||'',apply:(d:Blueprint,t:string)=>{d.premise=t;}})}>编辑主线</button></div>
        <p>{bp.premise}</p>
        {[['开局','opening'],['转折','midpoint'],['结局','ending']].map(([l,k])=>
          <Row key={k} name={l} value={bible?.mainline?.[k] || bible?.creation_contract?.mainline?.[k]}/>)}
        {bp.value_tracks?.map((t,i)=><section key={i} className="piece"><h3>{t.name}</h3><Row name="目标" value={t.goal}/>
          <Row name="推进" value={t.signals?.join('、')}/><Row name="阻力" value={t.setbacks?.join('、')}/></section>)}
      </>}
      <div className="row"><h3>{section?topics[section]:'长线谜团'}</h3>
        <button className="ghost" onClick={()=>note()}>新增</button></div>
      {rules[section]?.map((v,i)=><section className="piece" key={i}>
        <div className="row"><b className="kicker">{i+1}</b><button className="plain" onClick={()=>note(i)}><Pencil size={13}/>编辑</button></div>
        {typeof v==='string'?<p>{v}</p>:<><p>{v.ability}</p><Row name="限制" value={v.limit}/><Row name="代价" value={v.cost}/></>}
      </section>)}
      {!rules[section]?.length&&<p className="hint">还没有记录。</p>}
    </section></div>
  </div>;

  const searches = query===null?[]:[
    ...list.map(c=>({type:'章节',text:num(c.number)+' '+titleOf(c.number),body:storyOf(c),open:()=>move(2,c.number)})),
    ...chars.map((p,i)=>({type:'人物',text:nameOf(i),body:p.state,open:()=>move(3,i)})),
    ...clues.map((f,i)=>({type:'伏笔',text:f.seed,body:f.payoff,open:()=>move(4,i)})),
    ...rules.flatMap((arr,i)=>(arr||[]).map(v=>({type:topics[i],text:typeof v==='string'?v:v.ability,body:'',open:()=>move(5,i)}))),
  ].filter(v=>(v.text+' '+v.body).includes((query||'').trim())).slice(0,60);

  return (
    <AppModal title="创作大纲" size="5xl" className="od-modal" onClose={onClose} closeDisabled={saving}
      header={<header>
        <div className="heading"><PandaBlink/><h2>创作大纲</h2></div>
        <nav aria-label="大纲页面">
          {tabs.map(([t,Icon],i)=><button key={t} className={tab===i?'on':''} aria-pressed={tab===i} onClick={()=>move(i)}>
            <Icon size={16}/>{t}
          </button>)}
        </nav>
        <div className="tools">
          {undo&&<button aria-label="撤销上次修改" title="撤销上次修改" disabled={saving} onClick={()=>void save(undo,true)}><Undo2 size={16}/></button>}
          <button aria-label="搜索大纲" title="搜索大纲 (⌘K)" onClick={()=>setQuery('')}><Search size={16}/></button>
          <button aria-label="导出大纲" title="导出大纲" onClick={download}><Download size={16}/></button>
          <button aria-label="更多工具" title="更多工具 · 设计卡、导入、回填" onClick={()=>onClassic('progress')}><Settings size={16}/></button>
          <i className="sep"/><button aria-label="关闭" disabled={saving} onClick={onClose}><X size={18}/></button>
        </div>
      </header>}>
      <div className="od-screen" ref={screen}>
        {tab===0&&<div className="desk">{chapterList}{chapterBody}{checks}</div>}
        {tab===1&&overview}
        {tab===2&&<div className="desk od-catalog">{chapterList}<div>
          <div className="od-volumes"><button onClick={()=>onClassic('acts')}>查看篇纲</button>
            <button onClick={()=>onClassic('beats')}>情绪节拍</button>
            <button onClick={()=>onClassic('progress')}>设计卡与补全</button></div>
          {chapterBody}
        </div></div>}
        {tab===3&&characters}
        {tab===4&&threads}
        {tab===5&&settings}
      </div>
      {query!==null&&<AppModal title="搜索大纲" onClose={()=>setQuery(null)} className="od-pop">
        <div className="od-editor"><input autoFocus aria-label="搜索" value={query} placeholder="搜索章节、人物、伏笔或设定" onChange={ev=>setQuery(ev.target.value)}/>
          {searches.map((v,i)=><button key={i} className="od-item" onClick={v.open}><small>{v.type}</small>{v.text}</button>)}
          {!searches.length&&<p>没找到相关内容</p>}
        </div>
      </AppModal>}
      {mode&&<OutlineRevision bp={bp} plan={plan} start={selected} manual={mode==='manual'}
        save={save} onClose={()=>setMode(undefined)}/>}
      {edit&&<AppModal title={edit.label} onClose={()=>setEdit(undefined)} closeDisabled={saving} className="od-pop"
        footer={<div className="od-actions">
          {edit.remove&&<button className="popup-danger" disabled={saving} onClick={async()=>{
            if(edit.remove && await change(edit.remove)) setEdit(undefined);
          }}>移除本条</button>}
          <button className="popup-secondary" disabled={saving} onClick={()=>setEdit(undefined)}>取消</button>
          <button className="popup-primary" disabled={saving||!edit.value.trim()} onClick={async()=>{
            if(await change(d=>edit.apply(d,edit.value.trim())))setEdit(undefined);
          }}>保存修改</button>
        </div>}>
        <div className="od-editor"><textarea rows={9} autoFocus aria-label={edit.label} value={edit.value} onChange={ev=>setEdit({...edit,value:ev.target.value})}/></div>
      </AppModal>}
    </AppModal>
  );
}
