import type { SessionStats } from '@/types/stats'

interface StatsOverviewProps {
  stats: SessionStats
}

interface CardData {
  label: string
  value: string
}

export default function StatsOverview({ stats }: StatsOverviewProps) {
  const sessionCount = (stats.sessionInfo as Record<string, unknown>).sessionCount as number | undefined
  const cards: CardData[] = [
    ...(sessionCount != null ? [{
      label: 'Sessions',
      value: String(sessionCount),
    }] : []),
    {
      label: 'Total Hands',
      value: stats.sessionInfo.totalHands.toLocaleString(),
    },
    {
      label: 'Games',
      value: String(stats.sessionInfo.gameCount),
    },
    {
      label: 'Bot Types',
      value: stats.sessionInfo.botTypes.join(', '),
    },
    {
      label: 'Flop Seen',
      value: `${(stats.streetStats.flopSeenRate * 100).toFixed(1)}%`,
    },
    {
      label: 'Showdown Rate',
      value: `${(stats.streetStats.showdownRate * 100).toFixed(1)}%`,
    },
    {
      label: 'Anomalies',
      value: String(stats.anomalySummary.totalAnomalies),
    },
  ]

  if (stats.reentrySummary) {
    cards.push(
      {
        label: 'Total Entries',
        value: stats.reentrySummary.totalEntries.toLocaleString(),
      },
      {
        label: 'Re-entries',
        value: stats.reentrySummary.totalReentries.toLocaleString(),
      },
      {
        label: 'Avg Entries/Game',
        value: stats.reentrySummary.avgEntriesPerGame.toFixed(1),
      },
    )
  }

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
      {cards.map((card) => (
        <div
          key={card.label}
          className="bg-panel-dark rounded-lg p-4 flex flex-col items-center"
        >
          <span className="text-text-gold text-2xl font-mono font-bold">
            {card.value}
          </span>
          <span className="text-text-muted text-xs mt-1">{card.label}</span>
        </div>
      ))}
    </div>
  )
}
