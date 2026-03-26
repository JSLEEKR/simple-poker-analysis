import type { GameMode } from '@/types/config'

interface Props {
  value: GameMode
  onChange: (mode: GameMode) => void
}

const MODES: { value: GameMode; label: string }[] = [
  { value: 'tournament', label: 'Tournament' },
  { value: 'cash_6max', label: '6-Max Cash' },
  { value: 'cash_9max', label: '9-Max Cash' },
]

export default function GameTypeSelector({ value, onChange }: Props) {
  return (
    <div className="flex gap-2">
      {MODES.map((m) => (
        <button
          key={m.value}
          type="button"
          onClick={() => onChange(m.value)}
          className={`px-4 py-2 rounded font-medium text-sm transition-colors ${
            value === m.value
              ? 'bg-primary text-white'
              : 'bg-panel-dark text-text-muted hover:text-text-inverse'
          }`}
        >
          {m.label}
        </button>
      ))}
    </div>
  )
}
