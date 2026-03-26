import { useState } from 'react'
import type { AnomalySummary, AnomalyTypeDetail, AnomalyItem } from '@/types/stats'

interface AnomalySummaryPanelProps {
  summary: AnomalySummary
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}

const ANOMALY_LABELS: Record<string, string> = {
  fold_monster: 'Fold Monster Hand',
  no_raise_premium: 'No Raise Premium',
  fold_to_small_bet: 'Fold to Small Bet',
  call_with_air: 'Call with Air',
  never_bluff: 'Never Bluff',
  always_bluff: 'Always Bluff',
  check_nuts_river: 'Check Nuts River',
  limp_premium: 'Limp Premium',
  overbet_weak: 'Overbet Weak Hand',
  passive_postflop: 'Passive Postflop',
  bad_allin_call: 'Bad All-in Call',
}

const SEVERITY_COLORS: Record<string, string> = {
  high: 'bg-action-fold',
  medium: 'bg-action-allin',
  low: 'bg-text-muted/40',
}

const SEVERITY_TEXT_COLORS: Record<string, string> = {
  high: 'text-action-fold',
  medium: 'text-action-allin',
  low: 'text-text-muted',
}

const STREET_COLORS: Record<string, string> = {
  preflop: 'bg-action-call',
  flop: 'bg-primary',
  turn: 'bg-text-gold',
  river: 'bg-action-fold',
  overall: 'bg-text-muted/50',
}

type TabType = 'overview' | 'by_type' | 'examples'

export default function AnomalySummaryPanel({
  summary,
  onHandClick,
}: AnomalySummaryPanelProps) {
  const [activeTab, setActiveTab] = useState<TabType>('overview')
  const [expandedType, setExpandedType] = useState<string | null>(null)

  if (summary.totalAnomalies === 0) {
    return (
      <div className="bg-panel-dark rounded-lg p-4">
        <h3 className="text-text-inverse font-semibold text-sm mb-3">
          Anomaly Analysis
        </h3>
        <p className="text-primary text-sm">No anomalies detected</p>
      </div>
    )
  }

  const tabs: { key: TabType; label: string }[] = [
    { key: 'overview', label: 'Overview' },
    { key: 'by_type', label: 'By Type Detail' },
    { key: 'examples', label: 'Examples' },
  ]

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <h3 className="text-text-inverse font-semibold text-sm mb-1">
        Anomaly Analysis
      </h3>

      <div className="flex flex-wrap gap-3 mb-3 text-xs">
        <span className="text-text-muted">
          Total:{' '}
          <span className="text-action-fold font-mono font-bold">
            {summary.totalAnomalies}
          </span>
        </span>
        <span className="text-text-muted">
          Rate:{' '}
          <span className="text-text-gold font-mono">
            {summary.anomalyRate}%
          </span>
          <span className="text-text-muted/60"> per hand</span>
        </span>
        {summary.bySeverity ? (
          <>
            {summary.bySeverity.high ? (
              <span className="text-action-fold font-mono">
                {summary.bySeverity.high} high
              </span>
            ) : null}
            {summary.bySeverity.medium ? (
              <span className="text-action-allin font-mono">
                {summary.bySeverity.medium} medium
              </span>
            ) : null}
            {summary.bySeverity.low ? (
              <span className="text-text-muted font-mono">
                {summary.bySeverity.low} low
              </span>
            ) : null}
          </>
        ) : null}
      </div>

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

      {activeTab === 'overview' ? (
        <OverviewTab summary={summary} />
      ) : null}
      {activeTab === 'by_type' ? (
        <ByTypeTab
          details={summary.typeDetails}
          expandedType={expandedType}
          onToggle={(t) => setExpandedType(expandedType === t ? null : t)}
          onHandClick={onHandClick}
        />
      ) : null}
      {activeTab === 'examples' ? (
        <ExamplesTab anomalies={summary.topAnomalies} onHandClick={onHandClick} />
      ) : null}
    </div>
  )
}

function OverviewTab({ summary }: { summary: AnomalySummary }) {
  const maxTypeCount = Math.max(...Object.values(summary.byType), 1)
  const maxStreetCount = summary.byStreet
    ? Math.max(...Object.values(summary.byStreet), 1)
    : 1

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <div>
        <h4 className="text-text-muted text-xs mb-2">By Type</h4>
        <div className="space-y-1.5">
          {Object.entries(summary.byType)
            .sort(([, a], [, b]) => b - a)
            .map(([type, count]) => (
              <div key={type} className="flex items-center gap-2">
                <span className="text-[11px] text-text-inverse w-32 truncate shrink-0">
                  {ANOMALY_LABELS[type] ?? type}
                </span>
                <div className="flex-1 bg-white/5 rounded-full h-3.5 overflow-hidden">
                  <div
                    className="bg-action-fold/70 h-full rounded-full transition-all"
                    style={{ width: `${(count / maxTypeCount) * 100}%` }}
                  />
                </div>
                <span className="text-[11px] text-text-muted font-mono w-10 text-right">
                  {count}
                </span>
              </div>
            ))}
        </div>
      </div>

      <div>
        <h4 className="text-text-muted text-xs mb-2">By Street</h4>
        {summary.byStreet ? (
          <div className="space-y-1.5">
            {['preflop', 'flop', 'turn', 'river', 'overall']
              .filter((s) => (summary.byStreet[s] ?? 0) > 0)
              .map((street) => {
                const count = summary.byStreet[street] ?? 0
                return (
                  <div key={street} className="flex items-center gap-2">
                    <span className="text-[11px] text-text-inverse w-20 capitalize shrink-0">
                      {street}
                    </span>
                    <div className="flex-1 bg-white/5 rounded-full h-3.5 overflow-hidden">
                      <div
                        className={`${STREET_COLORS[street] ?? 'bg-primary'} h-full rounded-full transition-all opacity-70`}
                        style={{ width: `${(count / maxStreetCount) * 100}%` }}
                      />
                    </div>
                    <span className="text-[11px] text-text-muted font-mono w-10 text-right">
                      {count}
                    </span>
                  </div>
                )
              })}
          </div>
        ) : (
          <p className="text-text-muted text-xs">No street data</p>
        )}

        {summary.bySeverity ? (
          <div className="mt-4">
            <h4 className="text-text-muted text-xs mb-2">By Severity</h4>
            <div className="flex gap-1 h-4 rounded-full overflow-hidden">
              {(['high', 'medium', 'low'] as const).map((sev) => {
                const count = summary.bySeverity[sev] ?? 0
                if (count === 0) return null
                const pct = (count / summary.totalAnomalies) * 100
                return (
                  <div
                    key={sev}
                    className={`${SEVERITY_COLORS[sev]} transition-all flex items-center justify-center`}
                    style={{ width: `${pct}%` }}
                    title={`${sev}: ${count} (${pct.toFixed(1)}%)`}
                  >
                    {pct > 15 ? (
                      <span className="text-[9px] text-white font-bold">
                        {count}
                      </span>
                    ) : null}
                  </div>
                )
              })}
            </div>
            <div className="flex gap-3 mt-1">
              {(['high', 'medium', 'low'] as const).map((sev) => {
                const count = summary.bySeverity[sev] ?? 0
                if (count === 0) return null
                return (
                  <span
                    key={sev}
                    className={`text-[10px] ${SEVERITY_TEXT_COLORS[sev]}`}
                  >
                    {sev}: {count}
                  </span>
                )
              })}
            </div>
          </div>
        ) : null}

        {summary.perBotTypeRates && summary.perBotTypeRates.length > 0 ? (
          <div className="mt-4">
            <h4 className="text-text-muted text-xs mb-2">
              Anomaly Rate by Bot Type
            </h4>
            <div className="space-y-1">
              {summary.perBotTypeRates.map((r) => (
                <div key={r.botType} className="flex items-center gap-2 text-[11px]">
                  <span className="text-text-inverse w-16 truncate shrink-0">
                    {r.botType}
                  </span>
                  <span className="text-text-gold font-mono w-12 text-right">
                    {r.rate}%
                  </span>
                  <span className="text-text-muted">
                    ({r.anomalies}/{r.handsPlayed} hands)
                  </span>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}

function ByTypeTab({
  details,
  expandedType,
  onToggle,
  onHandClick,
}: {
  details: AnomalyTypeDetail[]
  expandedType: string | null
  onToggle: (type: string) => void
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}) {
  if (!details || details.length === 0) {
    return <p className="text-text-muted text-xs">No type details available</p>
  }

  return (
    <div className="space-y-1">
      {details.map((detail) => (
        <div key={detail.type} className="border border-white/5 rounded">
          <button
            className="w-full flex items-center gap-2 px-3 py-2 hover:bg-white/5 transition-colors"
            onClick={() => onToggle(detail.type)}
          >
            <span className="text-[10px] text-text-muted w-4">
              {expandedType === detail.type ? '\u25BC' : '\u25B6'}
            </span>
            <span className="text-xs text-text-inverse flex-1 text-left">
              {ANOMALY_LABELS[detail.type] ?? detail.type}
            </span>
            <span className="text-xs text-text-gold font-mono">
              {detail.count}
            </span>
            <span className="text-[10px] text-text-muted">
              ({detail.ratePerHand}% per hand)
            </span>
            <div className="flex gap-1">
              {detail.severityBreakdown.high ? (
                <span className="w-2 h-2 rounded-full bg-action-fold" title={`High: ${detail.severityBreakdown.high}`} />
              ) : null}
              {detail.severityBreakdown.medium ? (
                <span className="w-2 h-2 rounded-full bg-action-allin" title={`Medium: ${detail.severityBreakdown.medium}`} />
              ) : null}
              {detail.severityBreakdown.low ? (
                <span className="w-2 h-2 rounded-full bg-text-muted/50" title={`Low: ${detail.severityBreakdown.low}`} />
              ) : null}
            </div>
          </button>

          {expandedType === detail.type ? (
            <div className="px-3 pb-3 space-y-2 border-t border-white/5">
              <div className="flex gap-3 pt-2">
                {Object.entries(detail.severityBreakdown)
                  .filter(([, v]) => v > 0)
                  .map(([sev, count]) => (
                    <span
                      key={sev}
                      className={`text-[11px] ${SEVERITY_TEXT_COLORS[sev] ?? 'text-text-muted'}`}
                    >
                      {sev}: <span className="font-mono">{count}</span>
                    </span>
                  ))}
              </div>

              {Object.keys(detail.streetBreakdown).length > 0 ? (
                <div className="flex gap-2">
                  <span className="text-[10px] text-text-muted w-12 shrink-0">
                    Streets:
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(detail.streetBreakdown).map(([street, count]) => (
                      <span
                        key={street}
                        className="text-[11px] text-text-inverse"
                      >
                        {street}:{' '}
                        <span className="font-mono text-text-gold">{count}</span>
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              {detail.examples && detail.examples.length > 0 ? (
                <div>
                  <span className="text-[10px] text-text-muted">
                    Examples:
                  </span>
                  <div className="space-y-1 mt-1">
                    {detail.examples.map((ex, i) => (
                      <AnomalyRow
                        key={`${ex.handNumber}-${i}`}
                        anomaly={ex}
                        compact
                        onClick={onHandClick && ex.gameIndex !== undefined
                          ? () => onHandClick(ex.gameIndex, ex.handNumber, ex.sessionId, ex.sessionGameIndex)
                          : undefined}
                      />
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  )
}

function ExamplesTab({
  anomalies,
  onHandClick,
}: {
  anomalies: AnomalyItem[]
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}) {
  const [filter, setFilter] = useState<string>('all')

  const severities = ['all', 'high', 'medium', 'low']
  const filtered =
    filter === 'all'
      ? anomalies
      : anomalies.filter((a) => a.severity === filter)

  return (
    <div>
      <div className="flex gap-1 mb-2">
        {severities.map((sev) => (
          <button
            key={sev}
            className={`px-2 py-0.5 rounded text-[10px] font-medium transition-colors ${
              filter === sev
                ? 'bg-primary/30 text-primary'
                : 'bg-white/5 text-text-muted hover:text-text-inverse'
            }`}
            onClick={() => setFilter(sev)}
          >
            {sev === 'all' ? 'All' : sev.charAt(0).toUpperCase() + sev.slice(1)}
          </button>
        ))}
      </div>

      <div className="space-y-1 max-h-[400px] overflow-y-auto">
        {filtered.length === 0 ? (
          <p className="text-text-muted text-xs py-2">
            No anomalies matching filter
          </p>
        ) : (
          filtered.map((anomaly, i) => (
            <AnomalyRow
              key={`${anomaly.handNumber}-${anomaly.playerName}-${i}`}
              anomaly={anomaly}
              onClick={onHandClick && anomaly.gameIndex !== undefined
                ? () => onHandClick(anomaly.gameIndex, anomaly.handNumber, anomaly.sessionId, anomaly.sessionGameIndex)
                : undefined}
            />
          ))
        )}
      </div>
    </div>
  )
}

function AnomalyRow({
  anomaly,
  compact,
  onClick,
}: {
  anomaly: AnomalyItem
  compact?: boolean
  onClick?: () => void
}) {
  const ctx = anomaly.context

  return (
    <div
      className={`flex items-start gap-2 text-xs rounded px-1.5 py-1 transition-colors ${onClick ? 'cursor-pointer hover:bg-white/10 border border-transparent hover:border-primary/30' : ''}`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={onClick ? (e) => { if (e.key === 'Enter') onClick() } : undefined}
    >
      <span
        className={`px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0 ${SEVERITY_COLORS[anomaly.severity] ?? 'bg-text-muted/40'} text-white`}
      >
        {anomaly.severity.toUpperCase()}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 flex-wrap">
          {anomaly.handNumber > 0 ? (
            <span className={`${onClick ? 'text-primary underline' : 'text-text-muted'}`}>
              #{anomaly.handNumber}
            </span>
          ) : null}
          <span className="text-text-inverse font-medium">
            {anomaly.playerName}
          </span>
          {!compact ? (
            <span className="text-text-muted/60 text-[10px]">
              [{ANOMALY_LABELS[anomaly.anomalyType] ?? anomaly.anomalyType}]
            </span>
          ) : null}
        </div>
        <p className="text-text-muted truncate">{anomaly.description}</p>
        {ctx && !compact ? (
          <div className="flex flex-wrap gap-x-2 gap-y-0.5 mt-0.5">
            {ctx.hole_cards ? (
              <span className="text-[10px] text-text-gold">
                Cards: {String(ctx.hole_cards)}
              </span>
            ) : null}
            {ctx.hand_rank ? (
              <span className="text-[10px] text-primary">
                Rank: {String(ctx.hand_rank)}
              </span>
            ) : null}
            {ctx.pot !== undefined ? (
              <span className="text-[10px] text-text-muted">
                Pot: {String(ctx.pot)}
              </span>
            ) : null}
            {ctx.position ? (
              <span className="text-[10px] text-text-muted">
                Pos: {String(ctx.position)}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
      {onClick ? (
        <span className="text-primary/50 text-[10px] shrink-0 self-center">
          Replay
        </span>
      ) : null}
    </div>
  )
}
