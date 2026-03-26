import type { SimulationConfig } from '@/types/config'

interface Props {
  config: SimulationConfig
  onChange: (partial: Partial<SimulationConfig>) => void
}

function NumberField({ label, value, onChange, min = 0 }: {
  label: string; value: number; onChange: (v: number) => void; min?: number
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-text-muted">{label}</span>
      <input
        type="number"
        min={min}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="bg-panel-dark border border-divider rounded px-3 py-1.5 text-sm text-text-inverse w-full"
      />
    </label>
  )
}

export default function BlindConfig({ config, onChange }: Props) {
  const isCash = config.gameMode !== 'tournament'

  return (
    <div className="space-y-3">
      <h3 className="text-xs font-semibold text-text-muted uppercase tracking-wider">
        {isCash ? 'Cash Game Settings' : 'Tournament Settings'}
      </h3>

      <div className="grid grid-cols-2 gap-3">
        <NumberField label="Small Blind" value={config.smallBlind} onChange={(v) => onChange({ smallBlind: v })} min={1} />
        <NumberField label="Big Blind" value={config.bigBlind} onChange={(v) => onChange({ bigBlind: v })} min={1} />
      </div>

      {isCash ? (
        <div className="grid grid-cols-2 gap-3">
          <NumberField label="Buy-in Stack" value={config.buyInStack} onChange={(v) => onChange({ buyInStack: v })} min={100} />
          <NumberField label="Total Bankroll" value={config.totalBankroll} onChange={(v) => onChange({ totalBankroll: v })} min={100} />
          <NumberField label="Hands per Game" value={config.numHands} onChange={(v) => onChange({ numHands: v })} min={10} />
          <label className="flex flex-col gap-1">
            <span className="text-xs text-text-muted">Rake %</span>
            <input
              type="number"
              min={0}
              max={0.1}
              step={0.005}
              value={config.rakePct}
              onChange={(e) => {
                const v = Math.min(Number(e.target.value), 0.1)
                onChange({ rakePct: Math.max(0, v) })
              }}
              className="bg-panel-dark border border-divider rounded px-3 py-1.5 text-sm text-text-inverse w-full"
            />
            <span className="text-[10px] text-text-muted">Max 2% per hand (0.02)</span>
          </label>
          <label className="flex items-center gap-2 col-span-2">
            <input
              type="checkbox"
              checked={config.autoRebuy}
              onChange={(e) => onChange({ autoRebuy: e.target.checked })}
              className="accent-primary"
            />
            <span className="text-sm text-text-inverse">Auto Re-buy when busted</span>
          </label>
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-3">
          <NumberField label="Starting Chips" value={config.startingChips} onChange={(v) => onChange({ startingChips: v })} min={100} />
          <NumberField label="Blind Up (hands)" value={config.blindUpHands} onChange={(v) => onChange({ blindUpHands: v })} min={1} />
        </div>
      )}
    </div>
  )
}
