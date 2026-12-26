import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ComposerBar from '../ComposerBar';
import { listLLMEndpoints } from '../../../../lib/api';
vi.mock('../../../../lib/api',()=>({listLLMEndpoints:vi.fn()}));
vi.mock('sonner',()=>({toast:{error:vi.fn()}}));
it('lists all service models and keeps the chosen conversation model when services refresh',async()=>{
 const eps=[{id:18,name:'DeepSeek',model:'deepseek',kind:'text',service_name:'A'},{id:20,name:'Kimi',model:'kimi',kind:'text',service_name:'B'}];
 vi.mocked(listLLMEndpoints).mockResolvedValue(eps as Awaited<ReturnType<typeof listLLMEndpoints>>);
 const onChange=vi.fn();
 const props={hasQuote:false,input:'',onInputChange:vi.fn(),onSend:vi.fn(),onStop:vi.fn(),sending:false,styleTemplateName:null,onOpenStyle:vi.fn(),onOpenToolbox:vi.fn(),onKeyDown:vi.fn(),onModelEndpointChange:onChange};
 const {rerender}=render(<ComposerBar {...props} modelEndpointId={null}/>);
 await waitFor(()=>expect(onChange).toHaveBeenCalledWith(18));
 rerender(<ComposerBar {...props} modelEndpointId={20}/>);
 onChange.mockClear();
 fireEvent.click(screen.getByTitle('切换当前对话模型'));
 expect(screen.getByText('A / DeepSeek')).toBeInTheDocument();
 expect(screen.getByText('B / Kimi')).toBeInTheDocument();
 window.dispatchEvent(new Event('llm-endpoints-updated'));
 await waitFor(()=>expect(listLLMEndpoints).toHaveBeenCalledTimes(2));
 expect(onChange).not.toHaveBeenCalled();
});

it('未叠加时显示建书文风，选择和取消模板只切换外部名称', async () => {
  vi.mocked(listLLMEndpoints).mockResolvedValue([]);
  const props = {
    hasQuote: false, input: '', onInputChange: vi.fn(), onSend: vi.fn(), onStop: vi.fn(),
    sending: false, onOpenStyle: vi.fn(), onKeyDown: vi.fn(), bookStyleName: '番茄快节奏',
  };
  const view = render(<ComposerBar {...props} styleTemplateName={null} />);
  fireEvent.click(screen.getByRole('button', { name: '番茄快节奏' }));
  expect(props.onOpenStyle).toHaveBeenCalledOnce();
  view.rerender(<ComposerBar {...props} styleTemplateName="白描" />);
  expect(screen.getByText('白描').closest('button')).toHaveAttribute('title', '本书文风 · 番茄快节奏 / 叠加模板 · 白描');
  view.rerender(<ComposerBar {...props} styleTemplateName={null} />);
  expect(screen.getByText('番茄快节奏')).toBeVisible();
  view.rerender(<ComposerBar {...props} bookStyleName={undefined} styleTemplateName={null} />);
  expect(screen.getByText('本书文风')).toBeVisible();
  await waitFor(() => expect(listLLMEndpoints).toHaveBeenCalled());
});
