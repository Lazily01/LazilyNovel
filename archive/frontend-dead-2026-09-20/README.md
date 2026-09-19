# 前端死文件归档（2026-09-20）

## 为什么移到这里
这四个文件（+1 个只被它们引用的 css）在全仓**没有任何 import**，属已下线的旧实现。
按本仓约定「归档而非删除」保留，随时可 `git mv` 回去。

## 证据（逐个核实过，不是启发式判断）

| 文件 | 行数 | 证据 |
|---|---|---|
| `OutlinePage.tsx` | 558 | 全仓仅 `analysis/pages/AnalysisWorkspace.tsx:50` 的**注释**提到它（「已并入总概页/时间线页，保留文件供复用」）；无 import |
| `NovelMapGL.tsx` | 394 | 仅自引用。注释自称「WebGL 地图渲染组件 (Phase 1)」，已被 `NovelMap.tsx`（919 行，在跑）取代 |
| `PrintingView.tsx` | 122 | 仅自引用；其 `import './printing.css'` 是本仓唯一引用该 css 的地方 |
| `text.ts` | 21 | genWizard 目录内无任何 import |
| `printing.css` | — | 只被 `PrintingView.tsx` 引用（随它一起归档） |

**检测方式**：`grep -rn <basename> frontend/src` + 前端 `npm run build`。
基线构建绿（398ms），归档后再构建仍绿 → 确认无破坏。

## 注意
`OutlinePage.tsx` 的注释写着「保留文件供复用」——即**有人刻意留的**。
如果确实还要复用，从本目录 `git mv` 回 `frontend/src/analysis/pages/` 即可；
如果确定不再用，可以再删。
