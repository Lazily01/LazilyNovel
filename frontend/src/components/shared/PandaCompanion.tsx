import type { ReactNode } from 'react';

/** 4×2 帧表只在开窗时眨眼一次，不拉伸、旋转或循环摇摆角色。 */
export function PandaBlink() {
  return <span className="popup-panda-blink" role="img" aria-label="副笔" />;
}

const SCENES = {
  welcome: '/assets/ip/popups/panda-welcome.png',
  import: '/assets/ip/popups/panda-import.png',
  review: '/assets/ip/popups/panda-review.png',
};

export default function PandaCompanion({ scene, title, children }: {
  scene: keyof typeof SCENES;
  title: string;
  children: ReactNode;
}) {
  return (
    <aside className="popup-companion">
      <img src={SCENES[scene]} alt="副笔" width="154" height="132" />
      <h3>{title}</h3>
      <p>{children}</p>
    </aside>
  );
}

export function PopupSteps({ step, labels }: { step: 1 | 2; labels: readonly [string, string] }) {
  return (
    <ol className="popup-steps" data-step={step} aria-label="操作步骤">
      {labels.map((label, index) => (
        <li key={label} aria-current={step === index + 1 ? 'step' : undefined} data-complete={step > index + 1}>
          <span aria-hidden="true">{index + 1}</span>{label}
        </li>
      ))}
    </ol>
  );
}

export function PopupProgress({ label }: { label: string }) {
  return (
    <div className="popup-progress" role="status">
      <svg width="176" height="28" viewBox="0 0 176 28" fill="none" aria-hidden="true">
        <path d="M2 14H56Q66 14 72 6T90 14T112 14H174" stroke="currentColor" strokeWidth="1.5" />
      </svg>
      <span>{label}</span>
    </div>
  );
}
