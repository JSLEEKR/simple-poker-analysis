import { useEffect, useRef } from 'react'
import { useConfigStore } from '@/store/configStore'
import GameTypeSelector from './GameTypeSelector'
import SeatConfig from './SeatConfig'
import BlindConfig from './BlindConfig'
import RunConfig from './RunConfig'

interface Props {
  onComplete?: (sessionId: string) => void
}

export default function SimulationConfigPanel({ onComplete }: Props) {
  const { config, status, setGameMode, setBots, updateConfig, startSimulation, stopSimulation } = useConfigStore()

  const isRunning = status?.running === true
  const isComplete = !isRunning && (status?.gamesCompleted ?? 0) > 0 && !!status?.sessionId && (status?.gamesFailed ?? 0) === 0
  const calledRef = useRef<string | null>(null)

  // Auto-call onComplete when simulation finishes
  useEffect(() => {
    if (isComplete && status?.sessionId && calledRef.current !== status.sessionId) {
      calledRef.current = status.sessionId
      onComplete?.(status.sessionId)
    }
  }, [isComplete, status?.sessionId, onComplete])

  const handleStart = async () => {
    calledRef.current = null
    try {
      await startSimulation()
    } catch (err) {
      console.error('Failed to start simulation:', err)
    }
  }

  const progressPct = status?.progressPct ?? 0
  const completed = status?.gamesCompleted ?? 0
  const failed = status?.gamesFailed ?? 0
  const total = status?.totalGames ?? 0
  const elapsed = status?.elapsedSec ?? 0
  const errors = status?.errors ?? []
  const hasFailed = failed > 0

  return (
    <div className="space-y-5 p-4">
      {/* Game Type */}
      <GameTypeSelector value={config.gameMode} onChange={setGameMode} />

      {/* Blind / Stack Settings */}
      <BlindConfig config={config} onChange={updateConfig} />

      {/* Seat Assignment */}
      <SeatConfig bots={config.bots} onChange={setBots} />

      {/* Simulation Settings */}
      <RunConfig config={config} onChange={updateConfig} />

      {/* Action Bar */}
      <div className="flex items-center gap-4">
        {isRunning ? (
          <button
            type="button"
            onClick={stopSimulation}
            className="px-6 py-2.5 bg-action-fold hover:bg-action-fold/80 text-white font-bold rounded text-sm transition-colors"
          >
            Stop
          </button>
        ) : (
          <button
            type="button"
            onClick={handleStart}
            className="px-6 py-2.5 bg-primary hover:bg-primary-dark text-white font-bold rounded text-sm transition-colors"
          >
            Run Simulation
          </button>
        )}

        {status && (
          <div className="flex-1">
            {/* Progress bar */}
            <div className="flex items-center gap-3">
              <div className="flex-1 bg-panel-dark rounded-full h-3 overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${hasFailed ? 'bg-action-fold' : 'bg-primary'}`}
                  style={{ width: `${progressPct}%` }}
                />
              </div>
              <span className="text-text-muted text-xs font-mono whitespace-nowrap">
                {completed}/{total}
                {failed > 0 && <span className="text-action-fold ml-1">({failed} failed)</span>}
                {' '}({progressPct.toFixed(1)}%)
              </span>
            </div>
            <p className="text-text-muted text-xs mt-1">
              Elapsed: {elapsed.toFixed(0)}s
              {isComplete && status.sessionId && (
                <span className="text-primary ml-2">
                  Complete — session: {status.sessionId}
                </span>
              )}
            </p>
          </div>
        )}
      </div>

      {/* Error display */}
      {hasFailed && errors.length > 0 && (
        <div className="bg-action-fold/10 border border-action-fold/30 rounded p-3">
          <p className="text-action-fold text-xs font-bold mb-1">
            {failed} game(s) failed:
          </p>
          {errors.map((err, i) => (
            <p key={i} className="text-text-muted text-xs font-mono break-all">
              {err.slice(0, 300)}
            </p>
          ))}
        </div>
      )}
    </div>
  )
}
