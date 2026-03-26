import { useState, useMemo } from 'react'
import type { BotPerformance, ActionDistribution, RoiStat, GameProfitEntry } from '@/types/stats'
import PlayerDetailPopup from './PlayerDetailPopup'

interface BotComparisonTableProps {
  bots: BotPerformance[]
  actionDistribution: ActionDistribution
  roiStats?: RoiStat[]
  perGameProfit?: Record<string, GameProfitEntry[]>
}

type TabType = 'hud' | 'profit' | 'actions'

type SortKey = keyof BotPerformance

const HUD_COLUMNS: { key: SortKey; label: string; tip: string; format: (v: BotPerformance) => string }[] = [
  { key: 'botType', label: 'Bot', tip: '', format: (b) => b.botType },
  { key: 'vpipPct', label: 'VPIP', tip: 'Voluntarily Put In Pot', format: (b) => `${(b.vpipPct * 100).toFixed(1)}%` },
  { key: 'pfrPct', label: 'PFR', tip: 'Preflop Raise', format: (b) => `${(b.pfrPct * 100).toFixed(1)}%` },
  { key: 'af', label: 'AF', tip: 'Aggression Factor', format: (b) => b.af.toFixed(1) },
  { key: 'wtsdPct', label: 'WTSD', tip: 'Went To Showdown', format: (b) => `${(b.wtsdPct * 100).toFixed(1)}%` },
  { key: 'wsdPct', label: 'W$SD', tip: 'Won $ at Showdown', format: (b) => `${(b.wsdPct * 100).toFixed(1)}%` },
  { key: 'foldPct', label: 'Fold%', tip: 'Overall Fold %', format: (b) => `${(b.foldPct * 100).toFixed(1)}%` },
  { key: 'raisePct', label: 'Raise%', tip: 'Overall Raise %', format: (b) => `${(b.raisePct * 100).toFixed(1)}%` },
  { key: 'allinPct', label: 'All-in%', tip: 'All-in %', format: (b) => `${(b.allinPct * 100).toFixed(1)}%` },
]

export default function BotComparisonTable({
  bots,
  actionDistribution,
  roiStats,
  perGameProfit,
}: BotComparisonTableProps) {
  const [activeTab, setActiveTab] = useState<TabType>('profit')
  const [sortKey, setSortKey] = useState<SortKey>('avgFinish')
  const [sortAsc, setSortAsc] = useState(true)
  const [selectedPlayer, setSelectedPlayer] = useState<string | null>(null)

  const sorted = useMemo(() => {
    const copy = [...bots]
    copy.sort((a, b) => {
      const av = a[sortKey]
      const bv = b[sortKey]
      if (typeof av === 'string' && typeof bv === 'string') {
        return sortAsc ? av.localeCompare(bv) : bv.localeCompare(av)
      }
      const na = av as number
      const nb = bv as number
      return sortAsc ? na - nb : nb - na
    })
    return copy
  }, [bots, sortKey, sortAsc])

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortAsc(!sortAsc)
    } else {
      setSortKey(key)
      setSortAsc(key === 'avgFinish')
    }
  }

  const sortIcon = (key: SortKey) => {
    if (sortKey !== key) return ''
    return sortAsc ? ' \u25B2' : ' \u25BC'
  }

  const sortedRoi = useMemo(() => {
    if (!roiStats || roiStats.length === 0) return null
    return [...roiStats].sort((a, b) => b.roiPct - a.roiPct)
  }, [roiStats])

  const botStreetBreakdown = actionDistribution.byBotAndStreet

  const tabs: { key: TabType; label: string }[] = [
    { key: 'hud', label: 'HUD Stats' },
    { key: 'profit', label: 'Profit' },
    { key: 'actions', label: 'Actions' },
  ]

  const selectedRoi = sortedRoi?.find((r) => r.botName === selectedPlayer) ?? null
  const selectedBot = bots.find((b) => b.botType === selectedPlayer) ?? null
  const selectedTimeline = selectedPlayer && perGameProfit ? perGameProfit[selectedPlayer] ?? null : null

  const renderHudTable = () => (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-text-muted border-b border-divider">
            {HUD_COLUMNS.map((col) => (
              <th
                key={col.key}
                className={`py-2 px-2 cursor-pointer hover:text-text-inverse ${
                  col.key === 'botType' ? 'text-left' : 'text-right'
                }`}
                onClick={() => handleSort(col.key)}
                title={col.tip || col.label}
              >
                {col.label}
                {sortIcon(col.key)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((bot) => (
            <tr
              key={bot.botType}
              className="border-b border-divider/30 hover:bg-white/5"
            >
              {HUD_COLUMNS.map((col) => (
                <td
                  key={col.key}
                  className={`py-1.5 px-2 font-mono ${
                    col.key === 'botType'
                      ? 'text-left font-semibold text-text-inverse'
                      : 'text-right text-text-muted'
                  }`}
                >
                  {col.format(bot)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )

  const renderProfitTable = () => (
    <div className="overflow-x-auto">
      {sortedRoi && sortedRoi.length > 0 ? (
        <table className="w-full text-xs">
          <thead>
            <tr className="text-text-muted border-b border-divider">
              <th className="py-2 px-2 text-left">Bot</th>
              <th className="py-2 px-2 text-right">Games</th>
              <th className="py-2 px-2 text-right">Total Buy-in</th>
              <th className="py-2 px-2 text-right">Total Prize</th>
              <th className="py-2 px-2 text-right">Net Profit</th>
              <th className="py-2 px-2 text-right">ROI%</th>
            </tr>
          </thead>
          <tbody>
            {sortedRoi.map((roi) => (
              <tr
                key={roi.botName}
                className="border-b border-divider/30 hover:bg-white/10 cursor-pointer transition-colors"
                onClick={() => setSelectedPlayer(roi.botName)}
              >
                <td className="py-1.5 px-2 font-mono text-left text-text-inverse font-semibold">
                  {roi.botName}
                  <span className="text-primary/60 text-[10px] ml-1">{'\u25B6'}</span>
                </td>
                <td className="py-1.5 px-2 font-mono text-right text-text-muted">
                  {roi.totalEntries}
                </td>
                <td className="py-1.5 px-2 font-mono text-right text-action-fold">
                  {roi.totalBuyIn.toLocaleString()}
                </td>
                <td className="py-1.5 px-2 font-mono text-right text-text-gold">
                  {roi.totalPrize.toLocaleString()}
                </td>
                <td className={`py-1.5 px-2 font-mono text-right font-bold ${
                  roi.netProfit > 0 ? 'text-primary' : roi.netProfit < 0 ? 'text-action-fold' : 'text-text-muted'
                }`}>
                  {roi.netProfit > 0 ? '+' : ''}{roi.netProfit.toLocaleString()}
                </td>
                <td className={`py-1.5 px-2 font-mono text-right font-bold ${
                  roi.roiPct > 0 ? 'text-primary' : roi.roiPct < 0 ? 'text-action-fold' : 'text-text-muted'
                }`}>
                  {roi.roiPct > 0 ? '+' : ''}{roi.roiPct.toFixed(1)}%
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="text-text-muted text-xs py-4 text-center">No profit data available</p>
      )}
    </div>
  )

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <h3 className="text-text-inverse font-semibold text-sm mb-2">
        Bot Performance Comparison
      </h3>

      <div className="flex gap-1 border-b border-divider/30 mb-3">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            className={`px-3 py-1.5 text-xs font-medium transition-colors ${
              activeTab === tab.key
                ? 'text-primary border-b-2 border-primary'
                : 'text-text-muted hover:text-text-inverse'
            }`}
            onClick={() => setActiveTab(tab.key)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'hud' ? renderHudTable() : null}
      {activeTab === 'profit' ? renderProfitTable() : null}

      {activeTab === 'actions' ? (
        Object.keys(botStreetBreakdown).length > 0 ? (
          <div>
            <div className="space-y-3">
              {Object.entries(botStreetBreakdown).map(([botType, streets]) => (
                <div key={botType}>
                  <span className="text-xs font-mono text-text-inverse">
                    {botType}
                  </span>
                  <div className="flex gap-2 mt-1">
                    {['preflop', 'flop', 'turn', 'river'].map((street) => {
                      const s = streets[street]
                      if (!s || s.total === 0) return null
                      const total = s.total
                      return (
                        <div key={street} className="flex-1">
                          <div className="text-xs text-text-muted mb-0.5 capitalize">
                            {street}
                          </div>
                          <div className="flex h-3 rounded-full overflow-hidden">
                            {s.fold > 0 ? (
                              <div
                                className="bg-action-fold"
                                style={{ width: `${(s.fold / total) * 100}%` }}
                                title={`Fold: ${((s.fold / total) * 100).toFixed(1)}%`}
                              />
                            ) : null}
                            {s.check > 0 ? (
                              <div
                                className="bg-text-muted/40"
                                style={{ width: `${(s.check / total) * 100}%` }}
                                title={`Check: ${((s.check / total) * 100).toFixed(1)}%`}
                              />
                            ) : null}
                            {s.call > 0 ? (
                              <div
                                className="bg-action-call"
                                style={{ width: `${(s.call / total) * 100}%` }}
                                title={`Call: ${((s.call / total) * 100).toFixed(1)}%`}
                              />
                            ) : null}
                            {s.raise > 0 ? (
                              <div
                                className="bg-action-raise"
                                style={{ width: `${(s.raise / total) * 100}%` }}
                                title={`Raise: ${((s.raise / total) * 100).toFixed(1)}%`}
                              />
                            ) : null}
                            {s.allin > 0 ? (
                              <div
                                className="bg-action-allin"
                                style={{ width: `${(s.allin / total) * 100}%` }}
                                title={`All-in: ${((s.allin / total) * 100).toFixed(1)}%`}
                              />
                            ) : null}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
            <div className="flex gap-3 mt-3 text-xs text-text-muted">
              <span className="flex items-center gap-1">
                <span className="w-2 h-2 bg-action-fold rounded-sm inline-block" /> Fold
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2 h-2 bg-text-muted/40 rounded-sm inline-block" /> Check
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2 h-2 bg-action-call rounded-sm inline-block" /> Call
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2 h-2 bg-action-raise rounded-sm inline-block" /> Raise
              </span>
              <span className="flex items-center gap-1">
                <span className="w-2 h-2 bg-action-allin rounded-sm inline-block" /> All-in
              </span>
            </div>
          </div>
        ) : (
          <p className="text-text-muted text-xs">No action data available</p>
        )
      ) : null}

      {selectedPlayer ? (
        <PlayerDetailPopup
          playerName={selectedPlayer}
          roi={selectedRoi}
          bot={selectedBot}
          timeline={selectedTimeline}
          onClose={() => setSelectedPlayer(null)}
        />
      ) : null}
    </div>
  )
}
