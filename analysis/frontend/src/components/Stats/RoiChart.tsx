import type { RoiStat, ReentrySummary } from '@/types/stats'

interface RoiChartProps {
  roiStats: RoiStat[]
  reentrySummary?: ReentrySummary | null
}

export default function RoiChart({ roiStats, reentrySummary }: RoiChartProps) {
  if (roiStats.length === 0) return null

  const maxAbsRoi = Math.max(...roiStats.map((s) => Math.abs(s.roiPct)), 1)

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <h3 className="text-text-inverse font-semibold text-sm mb-3">
        ROI by Bot Type
      </h3>

      <div className="space-y-3">
        {roiStats.map((s) => {
          const barWidth = Math.abs(s.roiPct) / maxAbsRoi * 50
          const isPositive = s.roiPct >= 0

          return (
            <div key={s.botName || s.botType} className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-text-inverse font-mono">
                  {s.botName || s.botType}{s.botName ? ` (${s.botType})` : ''}
                  {s.entryBehavior && s.entryBehavior !== 'random' ? (
                    <span className={`ml-1.5 px-1 py-0.5 rounded text-[10px] ${
                      s.entryBehavior === 'no_reentry'
                        ? 'bg-action-fold/20 text-action-fold'
                        : 'bg-action-allin/20 text-action-allin'
                    }`}>
                      {s.entryBehavior === 'no_reentry' ? 'NO RE' : 'LATE REG'}
                    </span>
                  ) : null}
                </span>
                <span className="text-text-muted">
                  {s.totalEntries} entries | Buy-in: {s.totalBuyIn.toLocaleString()}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1 flex justify-end">
                  {!isPositive && (
                    <div
                      className="bg-action-fold h-4 rounded-l transition-all"
                      style={{ width: `${barWidth}%` }}
                    />
                  )}
                </div>
                <div className="w-px h-6 bg-white/20 shrink-0" />
                <div className="flex-1">
                  {isPositive && (
                    <div
                      className="bg-primary h-4 rounded-r transition-all"
                      style={{ width: `${barWidth}%` }}
                    />
                  )}
                </div>
                <div className="shrink-0 w-40 text-right">
                  <span
                    className={`text-xs font-mono ${
                      isPositive ? 'text-primary' : 'text-action-fold'
                    }`}
                  >
                    {isPositive ? '+' : ''}{s.roiPct.toFixed(1)}%
                  </span>
                  <span className="text-xs text-text-muted ml-2">
                    ({isPositive ? '+' : ''}{s.netProfit.toLocaleString()})
                  </span>
                </div>
              </div>
            </div>
          )
        })}
      </div>

      {reentrySummary ? (
        <div className="mt-4 pt-3 border-t border-white/10">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div>
              <div className="text-xs text-text-muted">Total Games</div>
              <div className="text-sm text-text-inverse font-mono">
                {reentrySummary.totalEntries > 0
                  ? Math.round(reentrySummary.totalEntries / Object.keys(reentrySummary.perBotAvgEntries).length || 1)
                  : 0}
              </div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Total Re-buys</div>
              <div className="text-sm text-text-inverse font-mono">
                {reentrySummary.totalReentries.toLocaleString()}
              </div>
            </div>
            <div>
              <div className="text-xs text-text-muted">House Rake</div>
              <div className="text-sm text-text-gold font-mono">
                {reentrySummary.totalRake.toLocaleString()}
              </div>
            </div>
            <div>
              <div className="text-xs text-text-muted">Rake per Bot (avg)</div>
              <div className="text-sm text-action-fold font-mono">
                {roiStats.length > 0
                  ? Math.round(reentrySummary.totalRake / roiStats.length).toLocaleString()
                  : 0}
              </div>
            </div>
          </div>

          {roiStats.length > 0 && reentrySummary.totalRake > 0 ? (
            <div className="mt-3">
              <div className="text-xs text-text-muted mb-1">Rake Impact per Bot</div>
              <div className="flex flex-wrap gap-2">
                {roiStats.map((s) => {
                  const rakeShare = Math.round(reentrySummary.totalRake / roiStats.length)
                  const profitWithoutRake = s.netProfit + rakeShare
                  return (
                    <span
                      key={s.botName}
                      className="text-xs bg-white/5 rounded px-2 py-1 text-text-inverse font-mono"
                    >
                      {s.botName}:
                      <span className="text-action-fold ml-1">-{rakeShare.toLocaleString()}</span>
                      <span className="text-text-muted ml-1">
                        ({profitWithoutRake > 0 ? '+' : ''}{profitWithoutRake.toLocaleString()} w/o rake)
                      </span>
                    </span>
                  )
                })}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
