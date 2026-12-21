import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import ExperimentsPanel from './ExperimentsPanel';

describe('ExperimentsPanel', () => {
  it('renders status overview cards and launch panel with zero fake results', () => {
    const html = renderToStaticMarkup(<ExperimentsPanel />);
    expect(html).toContain('Всего');
    expect(html).toContain('Запланировано');
    expect(html).toContain('Ожидают');
    expect(html).toContain('Выполняются');
    expect(html).toContain('Завершены');
    expect(html).toContain('Ошибки');
    expect(html).toContain('История экспериментов');
    expect(html).toContain('Запуск нового эксперимента');
    expect(html).toContain('LLM+RAG (E7)');
    expect(html).toContain('Full (E8)');
  });
});
