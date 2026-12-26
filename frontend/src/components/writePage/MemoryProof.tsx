import { LocateFixed, Quote } from 'lucide-react';

export default function MemoryProof({
  label,
  text,
  onLocate,
}: {
  label: string;
  text: string;
  onLocate?: (text: string) => void;
}) {
  return (
    <blockquote className="mem-proof">
      <div className="mem-flex">
        <Quote size={13} />
        {label}
        {onLocate && text.trim() && (
          <button type="button" className="mem-push mem-flex" onClick={() => onLocate(text)}>
            <LocateFixed size={13} />
            定位原文
          </button>
        )}
      </div>
      <p>{text}</p>
    </blockquote>
  );
}
