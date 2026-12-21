import './reading.css';
import { BookOpenCheck, ChevronDown } from 'lucide-react';

import type { ReadingReport } from '../../lib/api/chapterV2';

export function ReadingCheck({ report }: { report: ReadingReport }) {
  return (
    <details className="cv2-reading">
      <summary>
        <BookOpenCheck size={16} aria-hidden="true" />
        <strong>三章连读体检</strong>
        <span>
          第 {report.start}–{report.end} 章
        </span>
        <ChevronDown size={15} aria-hidden="true" />
      </summary>
      {report.sections.map(({ title, lines }) => (
        <section key={title}>
          <h4>{title}</h4>
          {lines.map((line, i) => (
            <p key={i}>{line}</p>
          ))}
        </section>
      ))}
    </details>
  );
}
