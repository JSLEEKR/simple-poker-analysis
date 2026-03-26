import type { BotEntry } from '@/types/config'
import { BOT_TYPES } from '@/types/config'

interface Props {
  bots: BotEntry[]
  onChange: (bots: BotEntry[]) => void
}

export default function SeatConfig({ bots, onChange }: Props) {
  const updateBot = (index: number, field: keyof BotEntry, value: string) => {
    const updated = [...bots]
    updated[index] = { ...updated[index], [field]: value }
    if (field === 'botType') {
      updated[index].playerName = `${value.charAt(0).toUpperCase() + value.slice(1)}-${index + 1}`
    }
    onChange(updated)
  }

  return (
    <div className="space-y-2">
      <h3 className="text-xs font-semibold text-text-muted uppercase tracking-wider">Seat Assignment</h3>
      <div className="grid gap-2">
        {bots.map((bot, i) => (
          <div key={bot.seat} className="flex items-center gap-3 bg-panel-dark/50 rounded px-3 py-2">
            <span className="text-text-muted text-xs font-mono w-8">#{bot.seat}</span>
            <input
              type="text"
              value={bot.playerName}
              onChange={(e) => updateBot(i, 'playerName', e.target.value)}
              className="bg-transparent border border-divider rounded px-2 py-1 text-sm text-text-inverse flex-1 min-w-0"
            />
            <select
              value={bot.botType}
              onChange={(e) => updateBot(i, 'botType', e.target.value)}
              className="bg-panel-dark border border-divider rounded px-2 py-1 text-sm text-text-inverse"
            >
              {BOT_TYPES.map((bt) => (
                <option key={bt.value} value={bt.value}>{bt.label}</option>
              ))}
            </select>
          </div>
        ))}
      </div>
    </div>
  )
}
