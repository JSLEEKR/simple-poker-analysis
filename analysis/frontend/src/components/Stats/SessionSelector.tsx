import { useState } from 'react'
import type { SimSession } from '@/types/stats'

interface SessionSelectorProps {
  sessions: SimSession[]
  selectedId: string | null
  onSelect: (sessionId: string) => void
  onDelete: (sessionId: string) => Promise<void>
  isLoading: boolean
}

function formatDate(iso: string): string {
  try {
    const d = new Date(iso)
    return d.toLocaleDateString('ko-KR', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

export default function SessionSelector({
  sessions,
  selectedId,
  onSelect,
  onDelete,
  isLoading,
}: SessionSelectorProps) {
  const [confirmId, setConfirmId] = useState<string | null>(null)

  const handleDelete = async () => {
    if (!confirmId) return
    await onDelete(confirmId)
    setConfirmId(null)
  }

  return (
    <div className="flex items-center gap-2">
      <select
        value={selectedId ?? ''}
        onChange={(e) => {
          if (e.target.value) onSelect(e.target.value)
        }}
        disabled={isLoading}
        className="bg-panel-dark border border-divider rounded-md px-3 py-2 text-sm
                   text-text-inverse focus:outline-none focus:ring-1 focus:ring-primary
                   min-w-[280px]"
      >
        <option value="">-- Select Session --</option>
        <option value="__all__">All Sessions (Unified)</option>
        {sessions.map((s) => (
          <option key={s.sessionId} value={s.sessionId}>
            [{s.gameCount}g] {formatDate(s.createdAt)} — {s.totalHands} hands (
            {s.botTypes.join(', ')})
          </option>
        ))}
      </select>

      {selectedId && selectedId !== '__all__' && (
        <>
          {confirmId === selectedId ? (
            <div className="flex items-center gap-1">
              <button
                onClick={handleDelete}
                className="px-2 py-1.5 text-xs bg-action-fold/20 text-action-fold border border-action-fold/30
                           rounded hover:bg-action-fold/30 transition-colors"
              >
                Confirm
              </button>
              <button
                onClick={() => setConfirmId(null)}
                className="px-2 py-1.5 text-xs text-text-muted border border-divider
                           rounded hover:text-text-inverse transition-colors"
              >
                Cancel
              </button>
            </div>
          ) : (
            <button
              onClick={() => setConfirmId(selectedId)}
              disabled={isLoading}
              className="px-2 py-1.5 text-xs text-text-muted border border-divider rounded
                         hover:text-action-fold hover:border-action-fold/30 transition-colors
                         disabled:opacity-50"
              title="Delete this session"
            >
              Delete
            </button>
          )}
        </>
      )}
    </div>
  )
}
