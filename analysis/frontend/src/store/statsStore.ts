import { create } from 'zustand'
import type { SimSession, SessionStats, HandReplayData, GameHandSummary } from '@/types/stats'

// ─── snake_case → camelCase conversion helpers ─────────────

function snakeToCamel(s: string): string {
  return s.replace(/_([a-z])/g, (_, c: string) => c.toUpperCase())
}

/** Convert keys of a flat object from snake_case to camelCase (non-recursive). */
function cc(obj: any): any {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return obj
  return Object.fromEntries(
    Object.entries(obj).map(([k, v]) => [snakeToCamel(k), v])
  )
}

function convertAnomalySummary(raw: any): any {
  if (!raw) {
    return {
      totalAnomalies: 0, anomalyRate: 0, byType: {}, byBot: {},
      bySeverity: {}, byStreet: {}, perBotTypeRates: [], typeDetails: [], topAnomalies: [],
    }
  }
  return {
    totalAnomalies: raw.total_anomalies ?? 0,
    anomalyRate: raw.anomaly_rate ?? 0,
    byType: raw.by_type ?? {},
    byBot: raw.by_bot ?? {},
    bySeverity: raw.by_severity ?? {},
    byStreet: raw.by_street ?? {},
    perBotTypeRates: (raw.per_bot_type_rates ?? []).map(cc),
    typeDetails: (raw.type_details ?? []).map((td: any) => ({
      ...cc(td),
      severityBreakdown: td.severity_breakdown ?? {},
      streetBreakdown: td.street_breakdown ?? {},
      examples: (td.examples ?? []).map((ex: any) => ({
        ...cc(ex),
        context: ex.context,
      })),
    })),
    topAnomalies: (raw.top_anomalies ?? []).map((a: any) => ({
      ...cc(a),
      context: a.context,
    })),
  }
}

function convertNotableHands(raw: any): any {
  if (!raw) return { totalNotable: 0, byCategory: {}, items: [] }
  return {
    totalNotable: raw.total_notable ?? 0,
    byCategory: raw.by_category ?? {},
    items: (raw.items ?? []).map((item: any) => ({
      ...cc(item),
      context: item.context,
    })),
  }
}

function convertStatsResponse(r: any): SessionStats {
  return {
    sessionInfo: cc(r.session_info) ?? { gameCount: 0, totalHands: 0, botTypes: [] },
    startingHandStats: (r.starting_hand_stats ?? []).map(cc),
    positionStats: (r.position_stats ?? []).map(cc),
    positionStatsByCount: r.position_stats_by_count
      ? Object.fromEntries(
          Object.entries(r.position_stats_by_count).map(([k, v]) => [k, (v as any[]).map(cc)])
        )
      : undefined,
    actionDistribution: cc(r.action_distribution) ?? { byStreet: {}, byBotAndStreet: {} },
    botPerformance: (r.bot_performance ?? []).map(cc),
    streetStats: cc(r.street_stats) ?? {
      totalHands: 0, flopSeenRate: 0, turnSeenRate: 0,
      riverSeenRate: 0, showdownRate: 0, avgPotAtShowdown: 0,
    },
    anomalySummary: convertAnomalySummary(r.anomaly_summary),
    notableHands: convertNotableHands(r.notable_hands),
    roiStats: r.roi_stats?.map(cc),
    reentrySummary: r.reentry_summary ? cc(r.reentry_summary) : undefined,
    gameHandIndex: r.game_hand_index?.map((g: any) => ({
      ...cc(g),
      hands: (g.hands ?? []).map(cc),
    })),
    perGameProfit: r.per_game_profit
      ? Object.fromEntries(
          Object.entries(r.per_game_profit).map(([k, v]) => [k, (v as any[]).map(cc)])
        )
      : undefined,
  }
}

function convertGameHands(r: any): any {
  return {
    ...cc(r),
    hands: (r.hands ?? []).map(cc),
  }
}

function convertHandReplay(r: any): any {
  return {
    ...cc(r),
    players: (r.players ?? []).map((p: any) => ({
      ...cc(p),
      name: p.player_name ?? p.name ?? '',
    })),
    actions: (r.actions ?? []).map((a: any) => ({
      ...cc(a),
      potAtTime: a.pot_at_time ?? a.pot_before ?? 0,
      stackAtTime: a.stack_at_time ?? a.stack_before ?? 0,
    })),
  }
}

// ─── Store ─────────────────────────────────────────────────

interface GameHandsResponse {
  gameIndex: number
  totalHands: number
  finalRankings: Record<string, unknown>[]
  reentryEvents: Record<string, unknown>[]
  hands: GameHandSummary[]
}

interface StatsStore {
  sessions: SimSession[]
  selectedSessionId: string | null
  sessionStats: SessionStats | null
  isLoading: boolean
  error: string | null
  handReplay: HandReplayData | null
  handReplayLoading: boolean
  gameHandsList: GameHandsResponse | null
  gameHandsLoading: boolean
  selectedGameIndex: number | null

  fetchSessions: () => Promise<void>
  fetchSessionStats: (sessionId: string) => Promise<void>
  fetchAllSessionStats: () => Promise<void>
  selectSession: (sessionId: string | null) => void
  deleteSession: (sessionId: string) => Promise<void>
  clearError: () => void
  fetchHandReplay: (sessionId: string, gameIndex: number, handNumber: number) => Promise<void>
  clearHandReplay: () => void
  fetchGameHands: (sessionId: string, gameIndex: number) => Promise<void>
  clearGameHands: () => void
  setSelectedGameIndex: (index: number | null) => void
}

export const useStatsStore = create<StatsStore>((set) => ({
  sessions: [],
  selectedSessionId: null,
  sessionStats: null,
  isLoading: false,
  error: null,
  handReplay: null,
  handReplayLoading: false,
  gameHandsList: null,
  gameHandsLoading: false,
  selectedGameIndex: null,

  fetchSessions: async () => {
    set({ isLoading: true, error: null })
    try {
      const res = await fetch('/api/stats/sessions')
      if (!res.ok) throw new Error('Failed to fetch sessions')
      const raw: any[] = await res.json()
      const data: SimSession[] = raw.map((s) => ({
        sessionId: s.session_id ?? s.sessionId ?? '',
        sessionType: s.session_type ?? s.sessionType ?? 'multi',
        gameCount: s.game_count ?? s.gameCount ?? 0,
        totalHands: s.total_hands ?? s.totalHands ?? 0,
        createdAt: s.created_at ?? s.createdAt ?? '',
        botTypes: s.bot_types ?? s.botTypes ?? [],
      }))
      set({ sessions: data, isLoading: false })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message, isLoading: false })
    }
  },

  fetchSessionStats: async (sessionId: string) => {
    set({ isLoading: true, error: null, selectedSessionId: sessionId })
    try {
      const res = await fetch(`/api/stats/sessions/${sessionId}`)
      if (!res.ok) throw new Error('Failed to fetch session stats')
      const raw = await res.json()
      const data = convertStatsResponse(raw)
      set({ sessionStats: data, isLoading: false })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message, isLoading: false })
    }
  },

  fetchAllSessionStats: async () => {
    set({ isLoading: true, error: null, selectedSessionId: '__all__' })
    try {
      const res = await fetch('/api/stats/all-sessions')
      if (!res.ok) throw new Error('Failed to fetch unified stats')
      const raw = await res.json()
      const data = convertStatsResponse(raw)
      set({ sessionStats: data, isLoading: false })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message, isLoading: false })
    }
  },

  selectSession: (sessionId: string | null) => {
    set({ selectedSessionId: sessionId, sessionStats: null })
  },

  deleteSession: async (sessionId: string) => {
    try {
      const res = await fetch(`/api/stats/sessions/${sessionId}`, { method: 'DELETE' })
      if (!res.ok) throw new Error('Failed to delete session')
      set((s) => ({
        sessions: s.sessions.filter((sess) => sess.sessionId !== sessionId),
        selectedSessionId: s.selectedSessionId === sessionId ? null : s.selectedSessionId,
        sessionStats: s.selectedSessionId === sessionId ? null : s.sessionStats,
      }))
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message })
    }
  },

  clearError: () => set({ error: null }),

  fetchHandReplay: async (sessionId: string, gameIndex: number, handNumber: number) => {
    set({ handReplayLoading: true, error: null, handReplay: null })
    try {
      const res = await fetch(
        `/api/stats/sessions/${sessionId}/hands/${gameIndex}/${handNumber}`,
      )
      if (!res.ok) throw new Error(`Hand #${handNumber} not found`)
      const raw = await res.json()
      const data: HandReplayData = convertHandReplay(raw)
      set({ handReplay: data, handReplayLoading: false })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message, handReplayLoading: false, handReplay: null })
    }
  },

  clearHandReplay: () => set({ handReplay: null }),

  fetchGameHands: async (sessionId: string, gameIndex: number) => {
    set({ gameHandsLoading: true, selectedGameIndex: gameIndex })
    try {
      const res = await fetch(
        `/api/stats/sessions/${sessionId}/games/${gameIndex}/hands`,
      )
      if (!res.ok) throw new Error('Failed to fetch game hands')
      const raw = await res.json()
      const data: GameHandsResponse = convertGameHands(raw)
      set({ gameHandsList: data, gameHandsLoading: false })
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unknown error'
      set({ error: message, gameHandsLoading: false })
    }
  },

  clearGameHands: () => set({ gameHandsList: null, selectedGameIndex: null }),

  setSelectedGameIndex: (index: number | null) => set({ selectedGameIndex: index }),
}))
