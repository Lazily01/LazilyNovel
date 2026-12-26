import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import OutlineWorkspace from '../OutlineWorkspace';
import { applyPlan, parseRevision, readPlan, revealCheck, type Revision } from '../outlineDesk';
import { saveBlueprint, type Blueprint } from '../../../lib/api/blueprint';
import { aiChatStream } from '../../../lib/api/chapters';

vi.mock('../../../lib/api/blueprint', () => ({saveBlueprint:vi.fn()}));
vi.mock('../../../lib/api/chapters', () => ({aiChatStream:vi.fn()}));
vi.mock('sonner', () => ({toast:{success:vi.fn(),error:vi.fn()}}));
const bp: Blueprint = {
  version:7, length_type:'short', spec:{total_chapters:4},
  acts:[{range:[1,2],chapters:[
    {number:1,name:'来信',summary:'发现阿禾的身份。'},
    {number:2,name:'旧街',story:'旧故事',summary:'阿禾离开旧街。',chapter_id:'x'},
  ],volumes:[{range:[1,2],chapters:[{number:2,name:'',summary:''}]}]}],
  progress:{latest_chapter:1,written_chapters:1}, foreshadowing:[{seed:'旧门票',payoff_chapter:2}],
};
const draft: Revision = {chapters:[{number:2,name:'车站',summary:'阿禾在车站等人。'},
  {number:3,name:'列车',summary:'列车抵达。'}],impacts:[],clues:[{index:0,chapter:3,payoff:'查验门票'}]};

describe('outline desk',()=>{
  it('protects drafts without counting them as written and keeps earlier gaps editable',()=>{
    const data=readPlan(bp,[
      {number:1,words:30,state:'written',title:'',version:1},
      {number:3,words:5,state:'draft',title:'',version:3},
      {number:4,words:40,state:'written',title:'',version:2},
    ]);
    expect(data).toMatchObject({next:2,atEnd:false,written:2,drafts:1});
    expect(data.locked(2)).toBe(false);
    expect(data.locked(3)).toBe(true);
    expect(()=>applyPlan(bp,draft,data.locked)).toThrow();
  });
  it('uses saved chapters rather than blank placeholders and keeps the original immutable',()=>{
    const data=readPlan(bp,[{number:1,words:30,title:'第一封信',version:2},{number:2,words:0,title:'',version:1}]);
    expect(data.next).toBe(2);
    expect(data.rows.get(2)?.name).toBe('旧街');
    const next=applyPlan(bp,draft,data.locked);
    expect(next.acts?.[0].chapters?.[1].story).toBe('阿禾在车站等人。');
    expect(next.acts?.[0].volumes?.[0].chapters?.[0].summary).toBe('阿禾在车站等人。');
    expect(next.foreshadowing?.[0].payoff_chapter_id).toBe(next.acts?.[0].chapters?.[2].chapter_id);
    expect(bp.acts?.[0].chapters?.[1].story).toBe('旧故事');
    expect(bp.foreshadowing?.[0].payoff_chapter).toBe(2);
    expect(()=>applyPlan(bp,draft,n=>n<=2)).toThrow();
    expect(()=>parseRevision('{"chapters":[{"number":1}]}',2,1)).toThrow();
    expect(revealCheck(readPlan(next),2,['阿禾身份须第3章才揭晓'],['阿禾'])?.earlier.number).toBe(1);
  });
  it('updates the right volume for long works and enforces target length',()=>{
    const book:Blueprint={length_type:'long',spec:{total_chapters:3},acts:[{range:[1,3],volumes:[
      {name:'一',range:[1,1],chapters:[{number:1}]},{name:'二',range:[2,3],chapters:[]},
    ]}],foreshadowing:bp.foreshadowing};
    expect(applyPlan(book,draft,n=>n<=1).acts?.[0].volumes?.[1].chapters?.length).toBe(2);
    expect(()=>applyPlan({...book,spec:{total_chapters:2}},draft,n=>n<=1)).toThrow();
  });
  it('offers a real diff, saves only on confirmation, then undoes against the new version',async()=>{
    vi.mocked(aiChatStream).mockImplementationOnce(async function*(){
      yield {event:'delta', data:JSON.stringify({chapters:[2,3,4].map(number=>({
        number,name:'改后'+number,summary:'新剧情'+number,cause:'因',goal:'目标',choice:'选择',cost:'代价',effect:'果',complication:'新困境',
      })),impacts:['核对身份'],clues:[]})};
      yield {event:'done',data:''};
    });
    vi.mocked(saveBlueprint).mockResolvedValueOnce({ok:true,version:8}).mockResolvedValueOnce({ok:true,version:9});
    function Host(){
      const [value,set]=useState(bp);
      return <OutlineWorkspace title="测试" storyId={33} bp={value} bible={null} totalWords={300}
        onChange={set} onClose={vi.fn()} onClassic={vi.fn()} onOpenWorld={vi.fn()}/>;
    }
    render(<Host/>);
    fireEvent.click(screen.getByText('试改后续走向'));
    fireEvent.change(screen.getByPlaceholderText(/写下想保留/),{target:{value:'主角失踪'}});
    fireEvent.click(screen.getByText('生成对照稿'));
    expect(await screen.findByText('核对身份')).toBeVisible();
    expect(saveBlueprint).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('确认采用'));
    await waitFor(()=>expect(saveBlueprint).toHaveBeenCalledWith(33,expect.anything(),7,true));
    fireEvent.click(await screen.findByLabelText('撤销上次修改'));
    await waitFor(()=>expect(saveBlueprint).toHaveBeenLastCalledWith(33,bp,8,true));
    expect(await screen.findByText('旧故事')).toBeVisible();
  });
});
