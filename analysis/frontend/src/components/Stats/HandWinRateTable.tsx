import { useState, useMemo } from 'react'
import type { StartingHandStat } from '@/types/stats'

interface HandWinRateTableProps {
  hands: StartingHandStat[]
}

type SortKey = keyof StartingHandStat

const INITIAL_SHOW = 30

const COLUMNS: { key: SortKey; label: string; format: (h: StartingHandStat) => string; color?: (h: StartingHandStat) => string }[] = [
  { key: 'hand', label: 'Hand', format: (h) => h.hand },
  { key: 'dealt', label: 'Dealt', format: (h) => String(h.dealt) },
  { key: 'winRate', label: 'Win%', format: (h) => `${(h.winRate * 100).toFixed(1)}%`, color: (h) => winRateColor(h.winRate) },
  { key: 'flopPct', label: 'Flop%', format: (h) => `${((h.flopPct ?? 0) * 100).toFixed(1)}%` },
  { key: 'turnPct', label: 'Turn%', format: (h) => `${((h.turnPct ?? 0) * 100).toFixed(1)}%` },
  { key: 'riverPct', label: 'River%', format: (h) => `${((h.riverPct ?? 0) * 100).toFixed(1)}%` },
  { key: 'showdownWinRate', label: 'SD Win%', format: (h) => h.showdowns > 0 ? `${(h.showdownWinRate * 100).toFixed(1)}%` : '-', color: (h) => h.showdowns > 0 ? winRateColor(h.showdownWinRate) : '' },
  { key: 'avgProfit', label: 'Profit(chip)', format: (h) => `${h.avgProfit > 0 ? '+' : ''}${h.avgProfit.toFixed(0)}`, color: (h) => profitColor(h.avgProfit) },
  { key: 'avgProfitBb', label: 'Profit(bb)', format: (h) => { const v = h.avgProfitBb ?? 0; return `${v > 0 ? '+' : ''}${v.toFixed(2)}` }, color: (h) => profitColor(h.avgProfitBb ?? 0) },
]

function winRateColor(rate: number): string {
  if (rate >= 0.5) return 'text-primary'
  if (rate >= 0.3) return 'text-text-gold'
  return 'text-action-fold'
}

function profitColor(profit: number): string {
  if (profit > 0) return 'text-primary'
  if (profit < 0) return 'text-action-fold'
  return 'text-text-muted'
}

export default function HandWinRateTable({ hands }: HandWinRateTableProps) {
  const [sortKey, setSortKey] = useState<SortKey>('dealt')
  const [sortAsc, setSortAsc] = useState(false)
  const [showAll, setShowAll] = useState(false)

  const sorted = useMemo(() => {
    const copy = [...hands]
    copy.sort((a, b) => {
      const av = a[sortKey]
      const bv = b[sortKey]
      if (typeof av === 'string' && typeof bv === 'string') {
        return sortAsc ? av.localeCompare(bv) : bv.localeCompare(av)
      }
      const na = av as number
      const nb = bv as number
      return sortAsc ? na - nb : nb - na
    })
    return copy
  }, [hands, sortKey, sortAsc])

  const visible = showAll ? sorted : sorted.slice(0, INITIAL_SHOW)

  const handleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortAsc(!sortAsc)
    } else {
      setSortKey(key)
      setSortAsc(false)
    }
  }

  const sortIcon = (key: SortKey) => {
    if (sortKey !== key) return ''
    return sortAsc ? ' \u25B2' : ' \u25BC'
  }

  return (
    <div className="bg-panel-dark rounded-lg p-4 flex flex-col h-full">
      <h3 className="text-text-inverse font-semibold text-sm mb-3">
        Starting Hand Win Rates
      </h3>
      <div className="overflow-x-auto flex-1 overflow-y-auto">
        <table className="w-full text-xs">
          <thead className="sticky top-0 bg-panel-dark">
            <tr className="text-text-muted border-b border-divider">
              {COLUMNS.map((col) => (
                <th
                  key={col.key}
                  className={`py-2 px-2 cursor-pointer hover:text-text-inverse whitespace-nowrap ${
                    col.key === 'hand' ? 'text-left' : 'text-right'
                  }`}
                  onClick={() => handleSort(col.key)}
                >
                  {col.label}{sortIcon(col.key)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map((h) => (
              <tr
                key={h.hand}
                className="border-b border-divider/30 hover:bg-white/5"
              >
                {COLUMNS.map((col) => (
                  <td
                    key={col.key}
                    className={`py-1.5 px-2 font-mono ${
                      col.key === 'hand'
                        ? 'text-left font-semibold text-text-inverse'
                        : 'text-right'
                    } ${col.color ? col.color(h) : 'text-text-muted'}`}
                  >
                    {col.format(h)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {hands.length > INITIAL_SHOW ? (
        <button
          type="button"
          onClick={() => setShowAll(!showAll)}
          className="mt-2 text-xs text-primary hover:text-primary-dark"
        >
          {showAll
            ? 'Show Top 30'
            : `Show All (${hands.length})`}
        </button>
      ) : null}
    </div>
  )
}
