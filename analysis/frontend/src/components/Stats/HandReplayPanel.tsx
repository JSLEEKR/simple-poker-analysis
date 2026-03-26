import { useState } from 'react'
import type { HandReplayData, HandReplayAction, HandReplayPlayer } from '@/types/stats'

interface HandReplayPanelProps {
  data: HandReplayData | null
  gameIndex?: number
  loading?: boolean
  onClose: () => void
}

const STREET_ORDER = ['preflop', 'flop', 'turn', 'river'] as const

function CardDisplay({ card }: { card: string }) {
  if (!card || card.length < 2) return <span>{card}</span>
  const rank = card.slice(0, -1)
  const suit = card.slice(-1)
  const suitMap: Record<string, { symbol: string; color: string }> = {
    h: { symbol: '\u2665', color: 'text-suit-red' },
    d: { symbol: '\u2666', color: 'text-suit-red' },
    s: { symbol: '\u2660', color: 'text-suit-black' },
    c: { symbol: '\u2663', color: 'text-suit-black' },
  }
  const s = suitMap[suit.toLowerCase()]
  if (!s) return <span>{card}</span>
  return (
    <span className="inline-flex items-center bg-card-face rounded px-1 py-0.5 text-xs font-mono font-bold mx-0.5">
      <span className="text-suit-black">{rank}</span>
      <span className={s.color}>{s.symbol}</span>
    </span>
  )
}

function CommunityCards({
  cards,
  upToStreet,
}: {
  cards: string[]
  upToStreet: string
}) {
  let count = 0
  if (upToStreet === 'flop') count = 3
  else if (upToStreet === 'turn') count = 4
  else if (upToStreet === 'river') count = 5
  const visible = cards.slice(0, count)

  if (visible.length === 0) return null
  return (
    <span className="inline-flex gap-0.5">
      {visible.map((c, i) => (
        <CardDisplay key={i} card={c} />
      ))}
    </span>
  )
}

const ACTION_COLORS: Record<string, string> = {
  fold: 'text-action-fold',
  check: 'text-action-call',
  call: 'text-action-call',
  raise: 'text-action-raise',
  allin: 'text-action-allin',
}

export default function HandReplayPanel({
  data,
  gameIndex,
  loading,
  onClose,
}: HandReplayPanelProps) {
  const [expandedReasoning, setExpandedReasoning] = useState<Set<number>>(
    new Set(),
  )

  const toggleReasoning = (actionOrder: number) => {
    setExpandedReasoning((prev) => {
      const next = new Set(prev)
      if (next.has(actionOrder)) next.delete(actionOrder)
      else next.add(actionOrder)
      return next
    })
  }

  const actionsByStreet: Record<string, HandReplayAction[]> = {}
  const playerMap: Record<number, HandReplayPlayer> = {}
  const winners: HandReplayPlayer[] = []

  if (data) {
    for (const street of STREET_ORDER) {
      const streetActions = data.actions.filter((a) => a.street === street)
      if (streetActions.length > 0) {
        actionsByStreet[street] = streetActions.sort(
          (a, b) => a.actionOrder - b.actionOrder,
        )
      }
    }
    for (const p of data.players) {
      playerMap[p.seat] = p
    }
    winners.push(...data.players.filter((p) => p.isWinner))
  }

  return (
    <>
      <div
        className="fixed inset-0 bg-black/50 z-40"
        onClick={onClose}
      />

      <div className="fixed top-0 right-0 h-full w-full sm:w-[480px] bg-panel-dark z-50 shadow-2xl overflow-y-auto border-l border-divider/30">
        {loading || !data ? (
          <div className="flex items-center justify-center h-full">
            <span className="text-text-muted text-sm">Loading hand...</span>
          </div>
        ) : (
          <>
            <div className="sticky top-0 bg-panel-dark/95 backdrop-blur border-b border-divider/30 px-4 py-3 flex items-center justify-between">
              <div>
                <h3 className="text-text-inverse font-semibold text-sm">
                  Hand #{data.handNumber}
                  {gameIndex !== undefined ? (
                    <span className="text-text-muted font-normal ml-1">
                      (Game {gameIndex + 1})
                    </span>
                  ) : null}
                </h3>
                <div className="flex gap-3 text-xs text-text-muted mt-0.5">
                  <span>
                    Pot:{' '}
                    <span className="text-text-gold font-mono">
                      {data.potTotal.toLocaleString()}
                    </span>
                  </span>
                  <span>
                    Blinds: {data.smallBlind}/{data.bigBlind}
                  </span>
                  <span>Level {data.blindLevel}</span>
                </div>
              </div>
              <button
                onClick={onClose}
                className="text-text-muted hover:text-text-inverse transition-colors text-lg px-2"
              >
                {'\u2715'}
              </button>
            </div>

            <div className="px-4 py-3 border-b border-divider/20">
              <h4 className="text-text-muted text-[10px] uppercase tracking-wider mb-2">
                Players
              </h4>
              <div className="space-y-1">
                {data.players.map((p) => (
                  <div
                    key={p.seat}
                    className={`flex items-center gap-2 text-xs ${
                      p.isWinner ? 'bg-primary/10 rounded px-1.5 py-1' : 'px-1.5 py-0.5'
                    }`}
                  >
                    <span className="text-text-muted w-6 shrink-0 font-mono">
                      S{p.seat}
                    </span>
                    <span className="text-text-inverse font-medium w-28 truncate shrink-0">
                      {p.name}
                      {p.entryCount && p.entryCount > 1 ? (
                        <span className="ml-1 text-[9px] bg-action-allin/30 text-action-allin rounded px-1 py-0.5 font-mono">
                          x{p.entryCount}
                        </span>
                      ) : null}
                    </span>
                    {p.position ? (
                      <span className="text-primary text-[10px] w-8 shrink-0">
                        {p.position}
                      </span>
                    ) : (
                      <span className="w-8 shrink-0" />
                    )}
                    <span className="shrink-0">
                      {p.holeCards && p.holeCards.length === 2 ? (
                        <>
                          <CardDisplay card={p.holeCards[0]} />
                          <CardDisplay card={p.holeCards[1]} />
                        </>
                      ) : (
                        <span className="text-text-muted text-[10px]">[fold]</span>
                      )}
                    </span>
                    <span className="flex-1 text-right font-mono text-[11px]">
                      <span className="text-text-muted">
                        {p.stackBefore.toLocaleString()}
                      </span>
                      <span className="text-text-muted mx-0.5">{'\u2192'}</span>
                      <span
                        className={
                          p.stackAfter > p.stackBefore
                            ? 'text-primary'
                            : p.stackAfter < p.stackBefore
                              ? 'text-action-fold'
                              : 'text-text-muted'
                        }
                      >
                        {p.stackAfter.toLocaleString()}
                      </span>
                    </span>
                    {p.isWinner ? (
                      <span className="text-primary text-[10px] font-bold shrink-0">
                        WIN
                      </span>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>

            {STREET_ORDER.map((street) => {
              const actions = actionsByStreet[street]
              if (!actions) return null
              return (
                <div key={street} className="px-4 py-3 border-b border-divider/10">
                  <div className="flex items-center gap-2 mb-2">
                    <h4 className="text-text-inverse text-xs font-semibold uppercase">
                      {street}
                    </h4>
                    {street !== 'preflop' ? (
                      <CommunityCards
                        cards={data.communityCards}
                        upToStreet={street}
                      />
                    ) : null}
                  </div>
                  <div className="space-y-1">
                    {actions.map((action) => {
                      const player = playerMap[action.seat]
                      const posLabel = player?.position
                        ? ` (${player.position})`
                        : ''
                      const showReasoning = expandedReasoning.has(
                        action.actionOrder,
                      )
                      return (
                        <div key={action.actionOrder}>
                          <button
                            className="w-full text-left flex items-start gap-2 text-xs hover:bg-white/5 rounded px-1 py-0.5 transition-colors"
                            onClick={() => toggleReasoning(action.actionOrder)}
                          >
                            <span className="text-text-muted w-24 shrink-0 truncate">
                              {action.playerName}
                              <span className="text-text-muted/60">
                                {posLabel}
                              </span>
                            </span>
                            <span
                              className={`font-semibold w-12 shrink-0 ${ACTION_COLORS[action.actionType] ?? 'text-text-inverse'}`}
                            >
                              {action.actionType.charAt(0).toUpperCase() +
                                action.actionType.slice(1)}
                            </span>
                            {action.amount > 0 ? (
                              <span className="text-text-gold font-mono w-16 shrink-0">
                                {action.amount.toLocaleString()}
                              </span>
                            ) : (
                              <span className="w-16 shrink-0" />
                            )}
                            <span className="text-text-muted/40 text-[10px] flex-1 text-right">
                              pot: {action.potAtTime.toLocaleString()}
                            </span>
                          </button>
                          {showReasoning && action.reasoning ? (
                            <div className="ml-6 pl-2 border-l-2 border-primary/30 text-[11px] text-text-muted/70 italic py-1 mb-1">
                              {action.reasoning}
                            </div>
                          ) : null}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )
            })}

            <div className="px-4 py-3">
              <h4 className="text-text-inverse text-xs font-semibold uppercase mb-2">
                Result
              </h4>
              {data.communityCards.length > 0 ? (
                <div className="mb-2">
                  <span className="text-text-muted text-[10px] mr-2">Board:</span>
                  {data.communityCards.map((c, i) => (
                    <CardDisplay key={i} card={c} />
                  ))}
                </div>
              ) : null}
              {winners.map((w) => (
                <div
                  key={w.seat}
                  className="flex items-center gap-2 text-xs bg-primary/10 rounded px-2 py-1.5 mb-1"
                >
                  <span className="text-primary font-bold">Winner:</span>
                  <span className="text-text-inverse font-medium">
                    {w.name}
                  </span>
                  {w.handRankName ? (
                    <span className="text-text-gold text-[11px]">
                      ({w.handRankName})
                    </span>
                  ) : null}
                  <span className="flex-1 text-right text-primary font-mono">
                    +{(w.stackAfter - w.stackBefore).toLocaleString()}
                  </span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </>
  )
}
