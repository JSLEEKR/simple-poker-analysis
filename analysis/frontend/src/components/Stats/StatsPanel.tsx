import { useEffect, useCallback, useRef, useState } from 'react'
import { useStatsStore } from '@/store/statsStore'
import SessionSelector from './SessionSelector'
import StatsOverview from './StatsOverview'
import HandWinRateTable from './HandWinRateTable'
import PositionProfitChart from './PositionProfitChart'
import BotComparisonTable from './BotComparisonTable'
import AnomalySummaryPanel from './AnomalySummaryPanel'
import NotableHandsPanel from './NotableHandsPanel'
import HandReplayPanel from './HandReplayPanel'
import RoiChart from './RoiChart'
import ProfitTimelineChart from './ProfitTimelineChart'
import GameHandBrowser from './GameHandBrowser'

type MainTab = 'ingame' | 'profit'

export default function StatsPanel() {
  const {
    sessions,
    selectedSessionId,
    sessionStats,
    isLoading,
    error,
    handReplay,
    handReplayLoading,
    fetchSessions,
    fetchSessionStats,
    fetchAllSessionStats,
    selectSession,
    deleteSession,
    fetchHandReplay,
    clearHandReplay,
  } = useStatsStore()

  const [mainTab, setMainTab] = useState<MainTab>('ingame')

  useEffect(() => {
    fetchSessions()
  }, [fetchSessions])

  useEffect(() => {
    if (!selectedSessionId && !isLoading && sessions.length > 0) {
      handleSelectSession(sessions[0].sessionId)
    }
  }, [selectedSessionId, isLoading, sessions])

  const handleSelectSession = (sessionId: string) => {
    selectSession(sessionId)
    if (sessionId === '__all__') {
      fetchAllSessionStats()
    } else {
      fetchSessionStats(sessionId)
    }
  }

  const replayGameIndexRef = useRef(0)

  const handleHandClick = useCallback(
    (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => {
      const resolvedSessionId = sessionId ?? selectedSessionId
      if (!resolvedSessionId || resolvedSessionId === '__all__') return
      const resolvedGameIndex = sessionGameIndex ?? gameIndex
      replayGameIndexRef.current = resolvedGameIndex
      fetchHandReplay(resolvedSessionId, resolvedGameIndex, handNumber)
    },
    [selectedSessionId, fetchHandReplay],
  )

  const mainTabs: { key: MainTab; label: string }[] = [
    { key: 'ingame', label: 'In-Game Analysis' },
    { key: 'profit', label: 'Profit & ROI' },
  ]

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <h2 className="text-2xl font-bold text-text-inverse">
          {selectedSessionId === '__all__' ? 'Bot Stats — All Sessions' : 'Bot Strategy Analysis'}
        </h2>
        <SessionSelector
          sessions={sessions}
          selectedId={selectedSessionId}
          onSelect={handleSelectSession}
          onDelete={deleteSession}
          isLoading={isLoading}
        />
      </div>

      {error ? (
        <div className="bg-action-fold/20 border border-action-fold/40 rounded-lg p-4 text-action-fold text-sm">
          {error}
        </div>
      ) : null}

      {isLoading && !sessionStats ? (
        <div className="flex items-center justify-center py-20">
          <div className="text-text-muted text-sm">Loading statistics...</div>
        </div>
      ) : null}

      {!selectedSessionId && !isLoading ? (
        <div className="flex items-center justify-center py-20">
          <div className="text-text-muted text-sm">
            Select a simulation session to view statistics
          </div>
        </div>
      ) : null}

      {sessionStats ? (
        <div className="space-y-6">
          <StatsOverview stats={sessionStats} />

          <div className="flex gap-1 border-b border-divider">
            {mainTabs.map((tab) => (
              <button
                key={tab.key}
                className={`px-4 py-2 text-sm font-medium transition-colors ${
                  mainTab === tab.key
                    ? 'text-primary border-b-2 border-primary'
                    : 'text-text-muted hover:text-text-inverse'
                }`}
                onClick={() => setMainTab(tab.key)}
              >
                {tab.label}
              </button>
            ))}
          </div>

          {mainTab === 'ingame' ? (
            <div className="space-y-6">
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
                <HandWinRateTable hands={sessionStats.startingHandStats} />
                <PositionProfitChart
                  positions={sessionStats.positionStats}
                  positionsByCount={sessionStats.positionStatsByCount}
                />
              </div>

              <BotComparisonTable
                bots={sessionStats.botPerformance}
                actionDistribution={sessionStats.actionDistribution}
                roiStats={sessionStats.roiStats}
                perGameProfit={sessionStats.perGameProfit}
              />

              {selectedSessionId !== '__all__' && sessionStats.gameHandIndex && sessionStats.gameHandIndex.length > 0 && selectedSessionId ? (
                <GameHandBrowser
                  gameHandIndex={sessionStats.gameHandIndex}
                  sessionId={selectedSessionId}
                  onHandClick={handleHandClick}
                />
              ) : null}

              <AnomalySummaryPanel
                summary={sessionStats.anomalySummary}
                onHandClick={handleHandClick}
              />

              <NotableHandsPanel
                summary={sessionStats.notableHands}
                onHandClick={handleHandClick}
              />
            </div>
          ) : null}

          {mainTab === 'profit' ? (
            <div className="space-y-6">
              {sessionStats.perGameProfit && Object.keys(sessionStats.perGameProfit).length > 0 ? (
                <ProfitTimelineChart perGameProfit={sessionStats.perGameProfit} />
              ) : null}

              {sessionStats.roiStats && sessionStats.roiStats.length > 0 ? (
                <RoiChart
                  roiStats={sessionStats.roiStats}
                  reentrySummary={sessionStats.reentrySummary}
                />
              ) : null}

              <BotComparisonTable
                bots={sessionStats.botPerformance}
                actionDistribution={sessionStats.actionDistribution}
                roiStats={sessionStats.roiStats}
                perGameProfit={sessionStats.perGameProfit}
              />
            </div>
          ) : null}
        </div>
      ) : null}

      {(handReplay || handReplayLoading) ? (
        <HandReplayPanel
          data={handReplay!}
          gameIndex={replayGameIndexRef.current}
          loading={handReplayLoading}
          onClose={clearHandReplay}
        />
      ) : null}
    </div>
  )
}
