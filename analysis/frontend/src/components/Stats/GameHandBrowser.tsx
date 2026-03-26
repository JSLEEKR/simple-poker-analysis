import { useCallback } from 'react'
import { useStatsStore } from '@/store/statsStore'
import type { GameHandIndex } from '@/types/stats'

interface GameHandBrowserProps {
  gameHandIndex: GameHandIndex[]
  sessionId: string
  onHandClick: (gameIndex: number, handNumber: number) => void
}

export default function GameHandBrowser({
  gameHandIndex,
  sessionId,
  onHandClick,
}: GameHandBrowserProps) {
  const {
    gameHandsList,
    gameHandsLoading,
    selectedGameIndex,
    fetchGameHands,
    clearGameHands,
  } = useStatsStore()

  const handleGameSelect = useCallback(
    (e: React.ChangeEvent<HTMLSelectElement>) => {
      const val = e.target.value
      if (val === '') {
        clearGameHands()
        return
      }
      const idx = parseInt(val, 10)
      fetchGameHands(sessionId, idx)
    },
    [sessionId, fetchGameHands, clearGameHands],
  )

  if (gameHandIndex.length === 0) return null

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-text-inverse font-semibold text-sm">
          Game Hand History
        </h3>
        <div className="flex items-center gap-2">
          <select
            className="bg-white/5 border border-white/10 rounded px-3 py-1.5 text-xs text-text-inverse focus:outline-none focus:border-primary"
            value={selectedGameIndex ?? ''}
            onChange={handleGameSelect}
          >
            <option value="">Select Game...</option>
            {gameHandIndex.map((g) => (
              <option key={g.gameIndex} value={g.gameIndex}>
                Game {g.gameIndex + 1} ({g.totalHands} hands)
              </option>
            ))}
          </select>
          {selectedGameIndex !== null && (
            <div className="flex gap-1">
              <button
                className="px-2 py-1 text-xs bg-white/5 hover:bg-white/10 text-text-inverse rounded disabled:opacity-30"
                disabled={selectedGameIndex <= 0}
                onClick={() => fetchGameHands(sessionId, selectedGameIndex - 1)}
              >
                Prev
              </button>
              <button
                className="px-2 py-1 text-xs bg-white/5 hover:bg-white/10 text-text-inverse rounded disabled:opacity-30"
                disabled={selectedGameIndex >= gameHandIndex.length - 1}
                onClick={() => fetchGameHands(sessionId, selectedGameIndex + 1)}
              >
                Next
              </button>
            </div>
          )}
        </div>
      </div>

      {gameHandsLoading ? (
        <div className="flex items-center justify-center py-8">
          <div className="text-text-muted text-xs">Loading hands...</div>
        </div>
      ) : null}

      {!gameHandsLoading && gameHandsList ? (
        <div>
          {gameHandsList.reentryEvents.length > 0 ? (
            <div className="mb-3 bg-action-allin/10 border border-action-allin/20 rounded p-2">
              <div className="text-xs text-action-allin font-semibold mb-1">
                Re-entry Events ({gameHandsList.reentryEvents.length})
              </div>
              <div className="flex flex-wrap gap-1">
                {gameHandsList.reentryEvents.map((ev, i) => (
                  <span
                    key={i}
                    className="text-xs bg-action-allin/20 rounded px-1.5 py-0.5 text-text-inverse"
                  >
                    Hand #{String(ev.handNumber ?? ev.hand_number)} {String(ev.name)} ({String(ev.type)})
                  </span>
                ))}
              </div>
            </div>
          ) : null}

          <div className="max-h-96 overflow-y-auto">
            <table className="w-full text-xs">
              <thead className="sticky top-0 bg-panel-dark">
                <tr className="text-text-muted border-b border-white/10">
                  <th className="text-left py-1.5 px-2">Hand #</th>
                  <th className="text-left py-1.5 px-2">Level</th>
                  <th className="text-left py-1.5 px-2">Blinds</th>
                  <th className="text-right py-1.5 px-2">Pot</th>
                  <th className="text-right py-1.5 px-2">Players</th>
                  <th className="text-left py-1.5 px-2">Winner</th>
                </tr>
              </thead>
              <tbody>
                {gameHandsList.hands.map((h) => (
                  <tr
                    key={h.handNumber}
                    className="border-b border-white/5 hover:bg-white/5 cursor-pointer transition-colors"
                    onClick={() =>
                      onHandClick(gameHandsList.gameIndex, h.handNumber)
                    }
                  >
                    <td className="py-1.5 px-2 text-text-inverse font-mono">
                      #{h.handNumber}
                    </td>
                    <td className="py-1.5 px-2 text-text-muted">{h.blindLevel}</td>
                    <td className="py-1.5 px-2 text-text-muted font-mono">
                      {h.smallBlind}/{h.bigBlind}
                    </td>
                    <td className="py-1.5 px-2 text-text-gold font-mono text-right">
                      {h.potTotal.toLocaleString()}
                    </td>
                    <td className="py-1.5 px-2 text-text-muted text-right">
                      {h.playerCount}
                    </td>
                    <td className="py-1.5 px-2 text-primary">
                      {h.winners.map((w) => w.name).join(', ') || '-'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-3 pt-2 border-t border-white/10 text-xs text-text-muted">
            Game {gameHandsList.gameIndex + 1} | {gameHandsList.totalHands} hands
          </div>
        </div>
      ) : null}

      {!gameHandsLoading && !gameHandsList ? (
        <div className="text-center py-6 text-xs text-text-muted">
          Select a game to browse its hand history
        </div>
      ) : null}
    </div>
  )
}
