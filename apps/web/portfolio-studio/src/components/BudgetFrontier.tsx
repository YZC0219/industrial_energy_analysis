import type { FrontierPoint } from '../types/portfolio';

interface Props {
  frontier: FrontierPoint[];
  onSelectBudget: (budget: number) => void;
}

function fmtYuan(value: number): string {
  return `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function BudgetFrontier({ frontier, onSelectBudget }: Props) {
  if (!frontier.length) return null;

  const w = 520;
  const h = 165;
  const padL = 56;
  const padR = 18;
  const padT = 16;
  const padB = 28;
  const maxX = Math.max(...frontier.map(p => p.budget_yuan), 1);
  const maxY = Math.max(...frontier.map(p => p.total_net_yuan), 1);
  const x = (v: number) => padL + (v / maxX) * (w - padL - padR);
  const y = (v: number) => h - padB - (v / maxY) * (h - padT - padB);
  const line = frontier.map(p => `${x(p.budget_yuan).toFixed(1)},${y(p.total_net_yuan).toFixed(1)}`).join(' ');

  return (
    <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-white">预算敏感性与有效前沿（0% – 150%）</h3>
        <span className="text-xs text-slate-400">点击下方预算档位一键重算全局最优解</span>
      </div>

      <svg
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label="预算有效前沿曲线"
        className="h-44 w-full rounded-xl bg-slate-950/80"
      >
        <line x1={padL} y1={padT} x2={padL} y2={h - padB} stroke="#334155" strokeWidth="1" />
        <line x1={padL} y1={h - padB} x2={w - padR} y2={h - padB} stroke="#334155" strokeWidth="1" />
        <text x={padL - 6} y={padT + 8} textAnchor="end" fill="#94a3b8" fontSize="10">
          {maxY.toFixed(0)}
        </text>
        <text x={padL - 6} y={h - padB} textAnchor="end" fill="#94a3b8" fontSize="10">
          0
        </text>
        <text x={w - padR} y={h - 8} textAnchor="end" fill="#94a3b8" fontSize="10">
          预算上限 {maxX.toFixed(0)} 元
        </text>
        <polyline fill="none" stroke="#10b981" strokeWidth="2.5" points={line} />
        {frontier.map((pt, idx) => (
          <g key={`${pt.budget_yuan}-${idx}`}>
            <circle
              cx={x(pt.budget_yuan)}
              cy={y(pt.total_net_yuan)}
              r={pt.current ? 5.5 : 3.5}
              fill={pt.current ? '#34d399' : '#0f172a'}
              stroke="#10b981"
              strokeWidth="2"
            />
          </g>
        ))}
      </svg>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {frontier.map((pt, idx) => (
          <button
            key={`tier-${pt.budget_yuan}-${idx}`}
            type="button"
            onClick={() => onSelectBudget(pt.budget_yuan)}
            className={`rounded-lg border px-2.5 py-1 text-xs transition ${
              pt.current
                ? 'border-emerald-500 bg-emerald-500/20 font-semibold text-emerald-200'
                : 'border-slate-700 bg-slate-950 text-slate-300 hover:border-emerald-500/50'
            }`}
          >
            预算 {fmtYuan(pt.budget_yuan)} → 净收益 {fmtYuan(pt.total_net_yuan)}
          </button>
        ))}
      </div>
    </div>
  );
}
