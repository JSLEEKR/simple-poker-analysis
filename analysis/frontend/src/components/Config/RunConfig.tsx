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

export default function RunConfig({ config, onChange }: Props) {
  return (
    <div className="space-y-3">
      <h3 className="text-xs font-semibold text-text-muted uppercase tracking-wider">Simulation Settings</h3>
      <div className="grid grid-cols-3 gap-3">
        <NumberField label="Number of Games" value={config.numGames} onChange={(v) => onChange({ numGames: v })} min={1} />
        <NumberField label="Parallel Workers" value={config.numWorkers} onChange={(v) => onChange({ numWorkers: v })} min={1} />
        <NumberField label="Memory Limit (MB)" value={config.memoryLimitMb} onChange={(v) => onChange({ memoryLimitMb: v })} min={256} />
      </div>
    </div>
  )
}
