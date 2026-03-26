import { useState } from 'react'
import type { PositionStat } from '@/types/stats'

interface PositionProfitChartProps {
  positions: PositionStat[]
  positionsByCount?: Record<string, PositionStat[]>
}

/** Label map: player count → tab label */
const COUNT_LABELS: Record<string, string> = {
  '2': 'HU',
  '3': '3-Ring',
  '4': '4-Ring',
  '5': '5-Ring',
  '6': '6-Ring',
  '7': '7-Ring',
  '8': '8-Ring',
  '9': '9-Ring',
}

function PositionBars({ positions }: { positions: PositionStat[] }) {
  if (positions.length === 0) {
    return (
      <div className="text-xs text-text-muted text-center py-4">
        No data for this table size
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {positions.map((p) => {
        const winPct = p.winRate * 100
        const vpipPct = p.vpip * 100
        const threeBetVal = (p.threeBetPct ?? 0) * 100
        const fourBetVal = (p.fourBetPlusPct ?? 0) * 100
        const profitSign = p.avgProfit >= 0 ? '+' : ''
        const profitColor =
          p.avgProfit > 0
            ? 'text-primary'
            : p.avgProfit < 0
              ? 'text-action-fold'
              : 'text-text-muted'

        return (
          <div key={p.position} className="flex items-center gap-3">
            <span className="text-xs text-text-inverse font-mono w-12 text-right shrink-0">
              {p.position}
            </span>
            <div className="flex-1 space-y-1">
              <div className="flex items-center gap-2">
                <div className="flex-1 bg-white/5 rounded-full h-3 overflow-hidden">
                  <div
                    className="bg-primary h-full rounded-full transition-all"
                    style={{ width: `${winPct}%` }}
                  />
                </div>
                <span className="text-xs text-primary font-mono w-14 text-right">
                  {(p.winRate * 100).toFixed(1)}%
                </span>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1 bg-white/5 rounded-full h-2 overflow-hidden">
                  <div
                    className="bg-text-gold/60 h-full rounded-full transition-all"
                    style={{ width: `${vpipPct}%` }}
                  />
                </div>
                <span className="text-xs text-text-gold font-mono w-14 text-right">
                  {(p.vpip * 100).toFixed(1)}%
                </span>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1 bg-white/5 rounded-full h-2 overflow-hidden">
                  <div
                    className="bg-action-allin/60 h-full rounded-full transition-all"
                    style={{ width: `${threeBetVal}%` }}
                  />
                </div>
                <span className="text-xs text-action-allin font-mono w-28 text-right">
                  {threeBetVal.toFixed(1)}%
                  <span className="text-text-muted ml-1">
                    W{((p.threeBetWinRate ?? 0) * 100).toFixed(0)}%
                  </span>
                </span>
              </div>
              <div className="flex items-center gap-2">
                <div className="flex-1 bg-white/5 rounded-full h-2 overflow-hidden">
                  <div
                    className="bg-action-fold/60 h-full rounded-full transition-all"
                    style={{ width: `${fourBetVal}%` }}
                  />
                </div>
                <span className="text-xs text-action-fold font-mono w-28 text-right">
                  {fourBetVal.toFixed(1)}%
                  <span className="text-text-muted ml-1">
                    W{((p.fourBetPlusWinRate ?? 0) * 100).toFixed(0)}%
                  </span>
                </span>
              </div>
            </div>
            <div className="flex flex-col items-end shrink-0 w-20">
              <span
                className={`text-xs font-mono ${profitColor}`}
              >
                {profitSign}
                {p.avgProfit.toFixed(0)}
              </span>
              <span className="text-[10px] text-text-muted font-mono">
                {p.hands} hands
              </span>
            </div>
          </div>
        )
      })}
    </div>
  )
}

export default function PositionProfitChart({
  positions,
  positionsByCount,
}: PositionProfitChartProps) {
  const [activeTab, setActiveTab] = useState('all')

  if (positions.length === 0) return null

  const countKeys = positionsByCount
    ? Object.keys(positionsByCount)
        .map(Number)
        .sort((a, b) => b - a)
        .map(String)
    : []

  const tabs = [
    { key: 'all', label: 'All' },
    ...countKeys.map((k) => ({
      key: k,
      label: COUNT_LABELS[k] || `${k}-Ring`,
    })),
  ]

  const activePositions =
    activeTab === 'all'
      ? positions
      : positionsByCount?.[activeTab] ?? []

  return (
    <div className="bg-panel-dark rounded-lg p-4 flex flex-col h-full">
      <h3 className="text-text-inverse font-semibold text-sm mb-3">
        Position Profitability
      </h3>

      {countKeys.length > 0 ? (
        <div className="flex flex-wrap gap-1 mb-4">
          {tabs.map((tab) => (
            <button
              key={tab.key}
              type="button"
              onClick={() => setActiveTab(tab.key)}
              className={`px-2.5 py-1 rounded text-xs font-mono transition-colors ${
                activeTab === tab.key
                  ? 'bg-primary text-white'
                  : 'bg-white/5 text-text-muted hover:text-text-inverse hover:bg-white/10'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      ) : null}

      <PositionBars positions={activePositions} />

      <div className="flex flex-wrap gap-4 mt-4 text-xs text-text-muted">
        <span className="flex items-center gap-1">
          <span className="w-3 h-2 bg-primary rounded-full inline-block" />
          Win Rate
        </span>
        <span className="flex items-center gap-1">
          <span className="w-3 h-2 bg-text-gold/60 rounded-full inline-block" />
          VPIP
        </span>
        <span className="flex items-center gap-1">
          <span className="w-3 h-2 bg-action-allin/60 rounded-full inline-block" />
          3Bet (ratio / W=win%)
        </span>
        <span className="flex items-center gap-1">
          <span className="w-3 h-2 bg-action-fold/60 rounded-full inline-block" />
          4Bet+ (ratio / W=win%)
        </span>
        <span className="flex items-center gap-1">
          Avg Profit
        </span>
      </div>
    </div>
  )
}
