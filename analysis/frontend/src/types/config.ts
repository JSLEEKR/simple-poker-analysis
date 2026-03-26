/** Simulation configuration types */

export type GameMode = 'tournament' | 'cash_6max' | 'cash_9max'

export interface BotEntry {
  seat: number
  playerName: string
  botType: string
  behavior: string
}

export interface SimulationConfig {
  gameMode: GameMode
  bots: BotEntry[]
  numGames: number
  numWorkers: number
  memoryLimitMb: number
  // Tournament
  startingChips: number
  blindLevels: { level: number; sb: number; bb: number }[] | null
  blindUpHands: number
  // Cash game
  smallBlind: number
  bigBlind: number
  buyInStack: number
  totalBankroll: number
  numHands: number
  autoRebuy: boolean
  rakePct: number
}

export interface SimulationStatus {
  running: boolean
  cancelled: boolean
  sessionId: string
  gamesCompleted: number
  gamesFailed: number
  totalGames: number
  elapsedSec: number
  progressPct: number
  errors: string[]
}

export const BOT_TYPES = [
  { value: 'cfr2', label: 'CFR2 Bot (Lv5+)' },
  { value: 'passive', label: 'Rock (Passive)' },
  { value: 'overplay', label: 'Whale (Overplay)' },
  { value: 'lag', label: 'Shark (LAG)' },
  { value: 'nit', label: 'Turtle (Nit)' },
  { value: 'station', label: 'Fish (Station)' },
  { value: 'maniac', label: 'Bomb (Maniac)' },
  { value: 'probot', label: 'Fox (Pro)' },
] as const

export const DEFAULT_CONFIG: SimulationConfig = {
  gameMode: 'cash_6max',
  bots: [
    { seat: 1, playerName: 'CFR2-1', botType: 'cfr2', behavior: '' },
    { seat: 2, playerName: 'CFR2-2', botType: 'cfr2', behavior: '' },
    { seat: 3, playerName: 'CFR2-3', botType: 'cfr2', behavior: '' },
    { seat: 4, playerName: 'CFR2-4', botType: 'cfr2', behavior: '' },
    { seat: 5, playerName: 'CFR2-5', botType: 'cfr2', behavior: '' },
    { seat: 6, playerName: 'CFR2-6', botType: 'cfr2', behavior: '' },
  ],
  numGames: 100,
  numWorkers: 4,
  memoryLimitMb: 4096,
  startingChips: 10000,
  blindLevels: null,
  blindUpHands: 30,
  smallBlind: 25,
  bigBlind: 50,
  buyInStack: 10000,
  totalBankroll: 100000,
  numHands: 500,
  autoRebuy: true,
  rakePct: 0.02,
}
