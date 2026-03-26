import { create } from 'zustand'
import type { SimulationConfig, SimulationStatus, GameMode, BotEntry } from '@/types/config'
import { DEFAULT_CONFIG } from '@/types/config'

interface ConfigState {
  config: SimulationConfig
  status: SimulationStatus | null
  polling: boolean

  setGameMode: (mode: GameMode) => void
  setBots: (bots: BotEntry[]) => void
  updateConfig: (partial: Partial<SimulationConfig>) => void

  startSimulation: () => Promise<void>
  stopSimulation: () => Promise<void>
  pollStatus: () => Promise<void>
  startPolling: () => void
  stopPolling: () => void
}

let pollInterval: ReturnType<typeof setInterval> | null = null

export const useConfigStore = create<ConfigState>((set, get) => ({
  config: DEFAULT_CONFIG,
  status: null,
  polling: false,

  setGameMode: (mode) => {
    const maxSeats = mode === 'cash_9max' || mode === 'tournament' ? 9 : 6
    const current = get().config
    const bots = current.bots.slice(0, maxSeats)
    // Pad with defaults if needed
    while (bots.length < maxSeats) {
      bots.push({
        seat: bots.length + 1,
        playerName: `CFR2-${bots.length + 1}`,
        botType: 'cfr2',
        behavior: '',
      })
    }
    set({ config: { ...current, gameMode: mode, bots } })
  },

  setBots: (bots) => set((s) => ({ config: { ...s.config, bots } })),

  updateConfig: (partial) => set((s) => ({ config: { ...s.config, ...partial } })),

  startSimulation: async () => {
    const { config } = get()
    const body = {
      game_mode: config.gameMode,
      bots: config.bots.map((b) => ({
        seat: b.seat,
        player_name: b.playerName,
        bot_type: b.botType,
        behavior: b.behavior,
      })),
      num_games: config.numGames,
      num_workers: config.numWorkers,
      memory_limit_mb: config.memoryLimitMb,
      starting_chips: config.startingChips,
      blind_levels: config.blindLevels,
      blind_up_hands: config.blindUpHands,
      small_blind: config.smallBlind,
      big_blind: config.bigBlind,
      buy_in_stack: config.buyInStack,
      total_bankroll: config.totalBankroll,
      num_hands: config.numHands,
      auto_rebuy: config.autoRebuy,
      rake_pct: config.rakePct,
    }

    // Set optimistic "running" status immediately so UI shows running state
    const { numGames } = config
    set({
      status: {
        running: true,
        cancelled: false,
        sessionId: '',
        gamesCompleted: 0,
        gamesFailed: 0,
        totalGames: numGames,
        elapsedSec: 0,
        progressPct: 0,
        errors: [],
      },
    })

    const res = await fetch('/api/simulation/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      set({ status: null })
      throw new Error(await res.text())
    }

    get().startPolling()
  },

  stopSimulation: async () => {
    await fetch('/api/simulation/stop', { method: 'POST' })
    get().stopPolling()
  },

  pollStatus: async () => {
    try {
      const res = await fetch('/api/simulation/status')
      if (res.ok) {
        const data = await res.json()
        const status: SimulationStatus = {
          running: data.running,
          cancelled: data.cancelled,
          sessionId: data.session_id ?? '',
          gamesCompleted: data.games_completed ?? 0,
          gamesFailed: data.games_failed ?? 0,
          totalGames: data.total_games ?? 0,
          elapsedSec: data.elapsed_sec ?? 0,
          progressPct: data.progress_pct ?? 0,
          errors: data.errors ?? [],
        }
        set({ status })
        if (!status.running && get().polling) {
          get().stopPolling()
        }
      }
    } catch {
      // ignore
    }
  },

  startPolling: () => {
    if (pollInterval) clearInterval(pollInterval)
    set({ polling: true })
    get().pollStatus()
    pollInterval = setInterval(() => get().pollStatus(), 1000)
  },

  stopPolling: () => {
    if (pollInterval) {
      clearInterval(pollInterval)
      pollInterval = null
    }
    set({ polling: false })
  },
}))
