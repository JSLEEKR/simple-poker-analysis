import { useMemo } from 'react'
import type { RoiStat, BotPerformance, GameProfitEntry } from '@/types/stats'

interface PlayerDetailPopupProps {
  playerName: string
  roi: RoiStat | null
  bot: BotPerformance | null
  timeline: GameProfitEntry[] | null
  onClose: () => void
}

function ProfitChart({ data }: { data: GameProfitEntry[] }) {
  const hasRake = data.some((d) => (d.cumulativeRake ?? 0) > 0)

  const { profitPts, rakePts, viewBox, zeroY, minVal, maxVal } = useMemo(() => {
    if (data.length === 0) return { profitPts: '', rakePts: '', viewBox: '0 0 300 120', zeroY: 60, minVal: 0, maxVal: 0 }

    const profitValues = data.map((d) => d.cumulativeProfit)
    const rakeValues = hasRake ? data.map((d) => -(d.cumulativeRake ?? 0)) : []
    const allValues = [...profitValues, ...rakeValues, 0]
    const mn = Math.min(...allValues)
    const mx = Math.max(...allValues)
    const range = mx - mn || 1

    const w = 300
    const h = 120
    const padY = 10

    const toPoint = (val: number, i: number) => {
      const x = data.length === 1 ? w / 2 : (i / (data.length - 1)) * w
      const y = padY + ((mx - val) / range) * (h - 2 * padY)
      return `${x.toFixed(1)},${y.toFixed(1)}`
    }

    const pPts = data.map((d, i) => toPoint(d.cumulativeProfit, i)).join(' ')
    const rPts = hasRake ? data.map((d, i) => toPoint(-(d.cumulativeRake ?? 0), i)).join(' ') : ''

    const zy = padY + ((mx - 0) / range) * (h - 2 * padY)

    return { profitPts: pPts, rakePts: rPts, viewBox: `0 0 ${w} ${h}`, zeroY: zy, minVal: mn, maxVal: mx }
  }, [data, hasRake])

  if (data.length === 0) {
    return <p className="text-text-muted text-xs text-center py-4">No game data</p>
  }

  const lastProfit = data[data.length - 1].cumulativeProfit
  const totalRake = hasRake ? (data[data.length - 1].cumulativeRake ?? 0) : 0

  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="text-text-muted text-[10px]">Cumulative Profit</span>
        <div className="flex items-center gap-2">
          {hasRake && (
            <span className="text-[10px] font-mono text-text-gold">
              Rake: -{totalRake.toLocaleString()}
            </span>
          )}
          <span className={`text-xs font-mono font-bold ${
            lastProfit > 0 ? 'text-primary' : lastProfit < 0 ? 'text-action-fold' : 'text-text-muted'
          }`}>
            {lastProfit > 0 ? '+' : ''}{lastProfit.toLocaleString()}
          </span>
        </div>
      </div>
      <svg viewBox={viewBox} className="w-full h-28" preserveAspectRatio="none">
        <line
          x1="0" y1={zeroY} x2="300" y2={zeroY}
          stroke="currentColor" strokeWidth="0.5" className="text-text-muted/30"
          strokeDasharray="4 2"
        />
        {data.length > 1 ? (
          <polygon
            points={`0,${zeroY} ${profitPts} 300,${zeroY}`}
            fill={lastProfit >= 0 ? 'rgba(127,176,105,0.15)' : 'rgba(239,68,68,0.15)'}
          />
        ) : null}
        {hasRake && rakePts && (
          <polyline
            points={rakePts}
            fill="none"
            stroke="#D4A843"
            strokeWidth="1.5"
            strokeDasharray="4 2"
            strokeLinejoin="round"
            opacity={0.7}
          />
        )}
        <polyline
          points={profitPts}
          fill="none"
          stroke={lastProfit >= 0 ? '#7FB069' : '#EF4444'}
          strokeWidth="2"
          strokeLinejoin="round"
        />
        {data.map((d, i) => {
          const x = data.length === 1 ? 150 : (i / (data.length - 1)) * 300
          const range = (maxVal - minVal) || 1
          const y = 10 + ((maxVal - d.cumulativeProfit) / range) * 100
          const rakeInfo = (d.rakePaid ?? 0) > 0 ? ` | Rake: -${d.rakePaid}` : ''
          return (
            <circle
              key={i}
              cx={x}
              cy={y}
              r="3"
              fill={d.netProfit >= 0 ? '#7FB069' : '#EF4444'}
              className="opacity-70"
            >
              <title>Game {d.gameIndex + 1}: {d.netProfit >= 0 ? '+' : ''}{d.netProfit}{rakeInfo}</title>
            </circle>
          )
        })}
      </svg>
      <div className="flex justify-between text-[9px] text-text-muted/60 mt-0.5">
        <span>Game 1</span>
        <div className="flex items-center gap-3">
          {hasRake && (
            <span className="flex items-center gap-1">
              <span className="inline-block w-3 border-t border-dashed" style={{ borderColor: '#D4A843' }} />
              Rake
            </span>
          )}
          <span>Game {data.length}</span>
        </div>
      </div>
    </div>
  )
}

export default function PlayerDetailPopup({
  playerName,
  roi,
  bot,
  timeline,
  onClose,
}: PlayerDetailPopupProps) {
  const hasRake = timeline?.some((d) => (d.cumulativeRake ?? 0) > 0) ?? false

  return (
    <>
      <div className="fixed inset-0 bg-black/50 z-40" onClick={onClose} />

      <div className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 z-50 w-[420px] max-h-[80vh] overflow-y-auto bg-panel-dark rounded-xl shadow-2xl border border-divider/30">
        <div className="sticky top-0 bg-panel-dark/95 backdrop-blur px-5 py-3 border-b border-divider/30 flex items-center justify-between">
          <h3 className="text-text-inverse font-bold text-sm">{playerName}</h3>
          <button
            onClick={onClose}
            className="text-text-muted hover:text-text-inverse transition-colors text-lg px-2"
          >
            {'\u2715'}
          </button>
        </div>

        <div className="px-5 py-4 space-y-4">
          {roi ? (
            <div>
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">Profit Overview</h4>
              <div className="grid grid-cols-3 gap-3">
                <div className="bg-app-bg/50 rounded-lg p-2.5 text-center">
                  <div className="text-text-muted text-[10px]">Total Buy-in</div>
                  <div className="text-action-fold font-mono text-sm font-bold">
                    {roi.totalBuyIn.toLocaleString()}
                  </div>
                </div>
                <div className="bg-app-bg/50 rounded-lg p-2.5 text-center">
                  <div className="text-text-muted text-[10px]">Total Prize</div>
                  <div className="text-text-gold font-mono text-sm font-bold">
                    {roi.totalPrize.toLocaleString()}
                  </div>
                </div>
                <div className="bg-app-bg/50 rounded-lg p-2.5 text-center">
                  <div className="text-text-muted text-[10px]">Net Profit</div>
                  <div className={`font-mono text-sm font-bold ${
                    roi.netProfit > 0 ? 'text-primary' : roi.netProfit < 0 ? 'text-action-fold' : 'text-text-muted'
                  }`}>
                    {roi.netProfit > 0 ? '+' : ''}{roi.netProfit.toLocaleString()}
                  </div>
                </div>
              </div>
              <div className="flex items-center justify-between mt-2 text-xs">
                <span className="text-text-muted">
                  {roi.totalEntries} game{roi.totalEntries !== 1 ? 's' : ''}
                </span>
                <span className={`font-mono font-bold ${
                  roi.roiPct > 0 ? 'text-primary' : roi.roiPct < 0 ? 'text-action-fold' : 'text-text-muted'
                }`}>
                  ROI: {roi.roiPct > 0 ? '+' : ''}{roi.roiPct.toFixed(1)}%
                </span>
              </div>
            </div>
          ) : null}

          {timeline && timeline.length > 0 ? (
            <div>
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">Profit Timeline</h4>
              <ProfitChart data={timeline} />
            </div>
          ) : null}

          {timeline && timeline.length > 0 ? (
            <div>
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">
                Per-Game Results
              </h4>
              <div className="max-h-40 overflow-y-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-text-muted border-b border-divider/30">
                      <th className="py-1 px-1.5 text-left">Game</th>
                      <th className="py-1 px-1.5 text-right">Buy-in</th>
                      <th className="py-1 px-1.5 text-right">Prize</th>
                      {hasRake && <th className="py-1 px-1.5 text-right">Rake</th>}
                      <th className="py-1 px-1.5 text-right">P/L</th>
                      <th className="py-1 px-1.5 text-right">Cumulative</th>
                    </tr>
                  </thead>
                  <tbody>
                    {timeline.map((g) => (
                      <tr key={g.gameIndex} className="border-b border-divider/10 hover:bg-white/5">
                        <td className="py-1 px-1.5 text-text-muted font-mono">#{g.gameIndex + 1}</td>
                        <td className="py-1 px-1.5 text-right text-action-fold font-mono">{g.buyIn}</td>
                        <td className="py-1 px-1.5 text-right text-text-gold font-mono">{g.prize}</td>
                        {hasRake && (
                          <td className="py-1 px-1.5 text-right text-text-gold font-mono">
                            {(g.rakePaid ?? 0) > 0 ? `-${g.rakePaid}` : '-'}
                          </td>
                        )}
                        <td className={`py-1 px-1.5 text-right font-mono font-bold ${
                          g.netProfit > 0 ? 'text-primary' : g.netProfit < 0 ? 'text-action-fold' : 'text-text-muted'
                        }`}>
                          {g.netProfit > 0 ? '+' : ''}{g.netProfit}
                        </td>
                        <td className={`py-1 px-1.5 text-right font-mono ${
                          g.cumulativeProfit > 0 ? 'text-primary' : g.cumulativeProfit < 0 ? 'text-action-fold' : 'text-text-muted'
                        }`}>
                          {g.cumulativeProfit > 0 ? '+' : ''}{g.cumulativeProfit}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}

          {bot ? (
            <div>
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">Tournament Stats</h4>
              <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
                <div className="flex justify-between">
                  <span className="text-text-muted">Games</span>
                  <span className="text-text-inverse font-mono">{bot.tournaments}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">Wins</span>
                  <span className="text-text-inverse font-mono">{bot.tournamentWins}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">ITM</span>
                  <span className="text-text-inverse font-mono">{bot.itmCount}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">Avg Finish</span>
                  <span className="text-text-inverse font-mono">{bot.avgFinish > 0 ? bot.avgFinish.toFixed(1) : '-'}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">Hands</span>
                  <span className="text-text-inverse font-mono">{bot.handsPlayed.toLocaleString()}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">Hand Win%</span>
                  <span className="text-text-inverse font-mono">{(bot.winRate * 100).toFixed(1)}%</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">SD Win%</span>
                  <span className="text-text-inverse font-mono">{(bot.showdownWinPct * 100).toFixed(1)}%</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-muted">Showdown%</span>
                  <span className="text-text-inverse font-mono">{(bot.showdownPct * 100).toFixed(1)}%</span>
                </div>
              </div>
            </div>
          ) : null}

          {bot ? (
            <div>
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">HUD Stats</h4>
              <div className="grid grid-cols-3 gap-2">
                {[
                  { label: 'VPIP', value: `${(bot.vpipPct * 100).toFixed(1)}%` },
                  { label: 'PFR', value: `${(bot.pfrPct * 100).toFixed(1)}%` },
                  { label: 'AF', value: bot.af.toFixed(1) },
                  { label: 'WTSD', value: `${(bot.wtsdPct * 100).toFixed(1)}%` },
                  { label: 'W$SD', value: `${(bot.wsdPct * 100).toFixed(1)}%` },
                  { label: 'Fold%', value: `${(bot.foldPct * 100).toFixed(1)}%` },
                ].map((stat) => (
                  <div key={stat.label} className="bg-app-bg/50 rounded px-2 py-1.5 text-center">
                    <div className="text-text-muted text-[9px]">{stat.label}</div>
                    <div className="text-text-inverse font-mono text-xs font-bold">{stat.value}</div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </>
  )
}
