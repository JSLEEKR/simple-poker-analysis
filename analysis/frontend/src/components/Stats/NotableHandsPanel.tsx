import { useState } from 'react'
import type { NotableHandsSummary, NotableHandItem } from '@/types/stats'

interface NotableHandsPanelProps {
  summary: NotableHandsSummary
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}

const CATEGORY_LABELS: Record<string, string> = {
  big_pot: 'Big Pot',
  big_pot_relative: 'Big Pot (3x+ Avg)',
  allin_showdown: 'All-in Showdown',
  all_in_preflop: 'Preflop All-in',
  good_bluff: 'Successful Bluff',
  good_value: 'Value Bet',
  hero_call: 'Hero Call',
  cooler: 'Cooler',
  bad_bluff: 'Failed Bluff',
  bad_call: 'Loose Call',
}

const CATEGORY_COLORS: Record<string, string> = {
  big_pot: 'text-text-gold',
  big_pot_relative: 'text-yellow-300',
  allin_showdown: 'text-purple-400',
  all_in_preflop: 'text-indigo-400',
  good_bluff: 'text-primary',
  good_value: 'text-action-call',
  hero_call: 'text-action-allin',
  cooler: 'text-action-fold',
  bad_bluff: 'text-red-400',
  bad_call: 'text-orange-400',
}

const CATEGORY_BG: Record<string, string> = {
  big_pot: 'bg-text-gold',
  big_pot_relative: 'bg-yellow-500',
  allin_showdown: 'bg-purple-500',
  all_in_preflop: 'bg-indigo-500',
  good_bluff: 'bg-primary',
  good_value: 'bg-action-call',
  hero_call: 'bg-action-allin',
  cooler: 'bg-action-fold',
  bad_bluff: 'bg-red-400',
  bad_call: 'bg-orange-400',
}

const RL_BADGE: Record<string, { label: string; color: string }> = {
  good: { label: 'GOOD', color: 'bg-primary/80 text-white' },
  bad: { label: 'BAD', color: 'bg-action-fold/80 text-white' },
  neutral: { label: 'NEUTRAL', color: 'bg-text-muted/40 text-white' },
}

type TabType = 'overview' | 'by_category' | 'examples'

export default function NotableHandsPanel({
  summary,
  onHandClick,
}: NotableHandsPanelProps) {
  const [activeTab, setActiveTab] = useState<TabType>('overview')
  const [expandedCategory, setExpandedCategory] = useState<string | null>(null)
  const [categoryFilter, setCategoryFilter] = useState<string>('all')

  if (summary.totalNotable === 0) {
    return (
      <div className="bg-panel-dark rounded-lg p-4">
        <h3 className="text-text-inverse font-semibold text-sm mb-3">
          Notable Hands
        </h3>
        <p className="text-text-muted text-sm">No notable hands detected</p>
      </div>
    )
  }

  const tabs: { key: TabType; label: string }[] = [
    { key: 'overview', label: 'Overview' },
    { key: 'by_category', label: 'By Category' },
    { key: 'examples', label: 'Examples' },
  ]

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <h3 className="text-text-inverse font-semibold text-sm mb-1">
        Notable Hands
      </h3>

      <div className="flex flex-wrap gap-3 mb-3 text-xs">
        <span className="text-text-muted">
          Total:{' '}
          <span className="text-text-gold font-mono font-bold">
            {summary.totalNotable}
          </span>
        </span>
        {Object.entries(summary.byCategory).map(([cat, count]) => (
          <span key={cat} className={CATEGORY_COLORS[cat] ?? 'text-text-muted'}>
            <span className="font-mono">{count}</span>{' '}
            {CATEGORY_LABELS[cat] ?? cat}
          </span>
        ))}
      </div>

      <div className="flex gap-1 border-b border-divider/30 mb-3">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            className={`px-3 py-1.5 text-xs font-medium transition-colors ${
              activeTab === tab.key
                ? 'text-primary border-b-2 border-primary'
                : 'text-text-muted hover:text-text-inverse'
            }`}
            onClick={() => setActiveTab(tab.key)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'overview' ? (
        <OverviewContent summary={summary} />
      ) : null}
      {activeTab === 'by_category' ? (
        <ByCategoryContent
          items={summary.items}
          byCategory={summary.byCategory}
          expandedCategory={expandedCategory}
          onToggle={(c) =>
            setExpandedCategory(expandedCategory === c ? null : c)
          }
          onHandClick={onHandClick}
        />
      ) : null}
      {activeTab === 'examples' ? (
        <ExamplesContent
          items={summary.items}
          filter={categoryFilter}
          onFilterChange={setCategoryFilter}
          onHandClick={onHandClick}
        />
      ) : null}
    </div>
  )
}

function OverviewContent({ summary }: { summary: NotableHandsSummary }) {
  const maxCount = Math.max(...Object.values(summary.byCategory), 1)

  const rlCounts: Record<string, number> = { good: 0, bad: 0, neutral: 0 }
  for (const item of summary.items) {
    const label = item.rlLabel || 'neutral'
    rlCounts[label] = (rlCounts[label] || 0) + 1
  }

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <div>
        <h4 className="text-text-muted text-xs mb-2">By Category</h4>
        <div className="space-y-1.5">
          {Object.entries(summary.byCategory)
            .sort(([, a], [, b]) => b - a)
            .map(([cat, count]) => (
              <div key={cat} className="flex items-center gap-2">
                <span className="text-[11px] text-text-inverse w-28 truncate shrink-0">
                  {CATEGORY_LABELS[cat] ?? cat}
                </span>
                <div className="flex-1 bg-white/5 rounded-full h-3.5 overflow-hidden">
                  <div
                    className={`${CATEGORY_BG[cat] ?? 'bg-primary'} h-full rounded-full transition-all opacity-70`}
                    style={{ width: `${(count / maxCount) * 100}%` }}
                  />
                </div>
                <span className="text-[11px] text-text-muted font-mono w-10 text-right">
                  {count}
                </span>
              </div>
            ))}
        </div>
      </div>

      <div>
        <h4 className="text-text-muted text-xs mb-2">RL Label Distribution</h4>
        <div className="flex gap-1 h-5 rounded-full overflow-hidden mb-2">
          {(['good', 'neutral', 'bad'] as const).map((label) => {
            const count = rlCounts[label] || 0
            if (count === 0) return null
            const pct = (count / summary.totalNotable) * 100
            const colors: Record<string, string> = {
              good: 'bg-primary',
              neutral: 'bg-text-muted/40',
              bad: 'bg-action-fold',
            }
            return (
              <div
                key={label}
                className={`${colors[label]} transition-all flex items-center justify-center`}
                style={{ width: `${pct}%` }}
                title={`${label}: ${count}`}
              >
                {pct > 15 ? (
                  <span className="text-[9px] text-white font-bold">
                    {count}
                  </span>
                ) : null}
              </div>
            )
          })}
        </div>
        <div className="flex gap-3">
          {(['good', 'neutral', 'bad'] as const).map((label) => {
            const count = rlCounts[label] || 0
            if (count === 0) return null
            const textColors: Record<string, string> = {
              good: 'text-primary',
              neutral: 'text-text-muted',
              bad: 'text-action-fold',
            }
            return (
              <span key={label} className={`text-[10px] ${textColors[label]}`}>
                {label}: {count}
              </span>
            )
          })}
        </div>
      </div>
    </div>
  )
}

function ByCategoryContent({
  items,
  byCategory,
  expandedCategory,
  onToggle,
  onHandClick,
}: {
  items: NotableHandItem[]
  byCategory: Record<string, number>
  expandedCategory: string | null
  onToggle: (category: string) => void
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}) {
  const categories = Object.entries(byCategory).sort(([, a], [, b]) => b - a)

  return (
    <div className="space-y-1">
      {categories.map(([cat, count]) => (
        <div key={cat} className="border border-white/5 rounded">
          <button
            className="w-full flex items-center gap-2 px-3 py-2 hover:bg-white/5 transition-colors"
            onClick={() => onToggle(cat)}
          >
            <span className="text-[10px] text-text-muted w-4">
              {expandedCategory === cat ? '\u25BC' : '\u25B6'}
            </span>
            <span
              className={`text-xs font-medium flex-1 text-left ${CATEGORY_COLORS[cat] ?? 'text-text-inverse'}`}
            >
              {CATEGORY_LABELS[cat] ?? cat}
            </span>
            <span className="text-xs text-text-gold font-mono">{count}</span>
          </button>

          {expandedCategory === cat ? (
            <div className="px-3 pb-3 space-y-1 border-t border-white/5 pt-2">
              {items
                .filter((item) => item.category === cat)
                .map((item, i) => (
                  <NotableHandRow
                    key={`${item.gameIndex}-${item.handNumber}-${i}`}
                    item={item}
                    onClick={onHandClick
                      ? () => onHandClick(item.gameIndex, item.handNumber, item.sessionId, item.sessionGameIndex)
                      : undefined}
                  />
                ))}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  )
}

function ExamplesContent({
  items,
  filter,
  onFilterChange,
  onHandClick,
}: {
  items: NotableHandItem[]
  filter: string
  onFilterChange: (filter: string) => void
  onHandClick?: (gameIndex: number, handNumber: number, sessionId?: string, sessionGameIndex?: number) => void
}) {
  const categories = ['all', 'big_pot', 'big_pot_relative', 'allin_showdown', 'all_in_preflop', 'good_bluff', 'good_value', 'hero_call', 'cooler', 'bad_bluff', 'bad_call']
  const filtered =
    filter === 'all' ? items : items.filter((item) => item.category === filter)

  return (
    <div>
      <div className="flex gap-1 mb-2 flex-wrap">
        {categories.map((cat) => (
          <button
            key={cat}
            className={`px-2 py-0.5 rounded text-[10px] font-medium transition-colors ${
              filter === cat
                ? 'bg-primary/30 text-primary'
                : 'bg-white/5 text-text-muted hover:text-text-inverse'
            }`}
            onClick={() => onFilterChange(cat)}
          >
            {cat === 'all' ? 'All' : CATEGORY_LABELS[cat] ?? cat}
          </button>
        ))}
      </div>

      <div className="space-y-1 max-h-[400px] overflow-y-auto">
        {filtered.length === 0 ? (
          <p className="text-text-muted text-xs py-2">
            No notable hands matching filter
          </p>
        ) : (
          filtered.map((item, i) => (
            <NotableHandRow
              key={`${item.gameIndex}-${item.handNumber}-${i}`}
              item={item}
              onClick={onHandClick
                ? () => onHandClick(item.gameIndex, item.handNumber, item.sessionId, item.sessionGameIndex)
                : undefined}
            />
          ))
        )}
      </div>
    </div>
  )
}

function NotableHandRow({
  item,
  onClick,
}: {
  item: NotableHandItem
  onClick?: () => void
}) {
  const badge = RL_BADGE[item.rlLabel] || RL_BADGE.neutral

  return (
    <div
      className={`w-full text-left flex items-start gap-2 text-xs rounded px-1.5 py-1 transition-colors ${onClick ? 'hover:bg-white/10 cursor-pointer border border-transparent hover:border-primary/30' : ''}`}
      onClick={onClick}
      role={onClick ? 'button' : undefined}
    >
      <span
        className={`px-1.5 py-0.5 rounded text-[10px] font-semibold shrink-0 ${badge.color}`}
      >
        {badge.label}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5 flex-wrap">
          <span className={`${onClick ? 'text-primary underline' : 'text-text-muted'}`}>
            #{item.handNumber}
          </span>
          <span className="text-text-inverse font-medium">
            {item.playerName}
          </span>
          <span
            className={`text-[10px] ${CATEGORY_COLORS[item.category] ?? 'text-text-muted'}`}
          >
            [{CATEGORY_LABELS[item.category] ?? item.category}]
          </span>
          <span className="text-text-gold font-mono text-[10px]">
            pot: {item.potTotal.toLocaleString()}
          </span>
        </div>
        <p className="text-text-muted truncate">{item.description}</p>
      </div>
      {onClick ? (
        <span className="text-primary/50 text-[10px] shrink-0 self-center">
          Replay
        </span>
      ) : null}
    </div>
  )
}
