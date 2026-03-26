/** Types for the simulation statistics dashboard. */

export interface SimSession {
  sessionId: string
  sessionType: 'multi' | 'single' | 'user_game'
  gameCount: number
  totalHands: number
  createdAt: string
  botTypes: string[]
}

export interface StartingHandStat {
  hand: string
  dealt: number
  won: number
  winRate: number
  showdowns: number
  showdownWinRate: number
  avgProfit: number
  avgProfitBb: number
  flopPct: number
  turnPct: number
  riverPct: number
}

export interface PositionStat {
  position: string
  hands: number
  won: number
  winRate: number
  avgProfit: number
  vpip: number
  threeBetPct: number
  fourBetPlusPct: number
  threeBetWinRate: number
  fourBetPlusWinRate: number
}

export interface StreetActionCounts {
  fold: number
  check: number
  call: number
  raise: number
  allin: number
  total: number
}

export interface ActionDistribution {
  byStreet: Record<string, StreetActionCounts>
  byBotAndStreet: Record<string, Record<string, StreetActionCounts>>
}

export interface BotPerformance {
  botType: string
  tournaments: number
  tournamentWins: number
  itmCount: number
  avgFinish: number
  handsPlayed: number
  handsWon: number
  winRate: number
  foldPct: number
  callPct: number
  raisePct: number
  allinPct: number
  showdownPct: number
  showdownWinPct: number
  avgProfit: number
  totalProfit: number
  totalWagered: number
  // HUD stats
  vpipPct: number
  pfrPct: number
  af: number
  wtsdPct: number
  wsdPct: number
}

export interface StreetStats {
  totalHands: number
  flopSeenRate: number
  turnSeenRate: number
  riverSeenRate: number
  showdownRate: number
  avgPotAtShowdown: number
}

export interface AnomalyItem {
  anomalyType: string
  severity: string
  handNumber: number
  gameIndex: number
  rlLabel?: string
  playerName: string
  botType: string
  description: string
  context?: Record<string, unknown>
  sessionId?: string
  sessionGameIndex?: number
}

export interface AnomalyTypeDetail {
  type: string
  count: number
  ratePerHand: number
  severityBreakdown: Record<string, number>
  streetBreakdown: Record<string, number>
  examples: AnomalyItem[]
}

export interface BotTypeAnomalyRate {
  botType: string
  anomalies: number
  handsPlayed: number
  rate: number
}

export interface AnomalySummary {
  totalAnomalies: number
  anomalyRate: number
  byType: Record<string, number>
  byBot: Record<string, number>
  bySeverity: Record<string, number>
  byStreet: Record<string, number>
  perBotTypeRates: BotTypeAnomalyRate[]
  typeDetails: AnomalyTypeDetail[]
  topAnomalies: AnomalyItem[]
}

export interface NotableHandItem {
  category: string
  rlLabel: string
  gameIndex: number
  handNumber: number
  playerName: string
  botType: string
  potTotal: number
  description: string
  context?: Record<string, unknown>
  sessionId?: string
  sessionGameIndex?: number
}

export interface NotableHandsSummary {
  totalNotable: number
  byCategory: Record<string, number>
  items: NotableHandItem[]
}

export interface HandReplayAction {
  seat: number
  playerName: string
  botType: string
  street: string
  actionType: string
  amount: number
  reasoning: string
  validActions: string[]
  stackAtTime: number
  potAtTime: number
  actionOrder: number
  thinkTimeMs?: number
}

export interface HandReplayPlayer {
  seat: number
  name: string
  botType: string
  holeCards: string[]
  position?: string
  stackBefore: number
  stackAfter: number
  isWinner: boolean
  wentToShowdown: boolean
  handRankName?: string
  entryCount?: number
}

export interface HandReplayData {
  handNumber: number
  dealerSeat: number
  smallBlind: number
  bigBlind: number
  blindLevel: number
  communityCards: string[]
  potTotal: number
  players: HandReplayPlayer[]
  actions: HandReplayAction[]
  winners: Record<string, unknown>[]
  startedAt?: string
  finishedAt?: string
  durationMs?: number
}

export interface RoiStat {
  botType: string
  botName: string
  totalEntries: number
  totalBuyIn: number
  totalPrize: number
  netProfit: number
  roiPct: number
  entryBehavior?: string
}

export interface ReentrySummary {
  totalReentries: number
  totalEntries: number
  avgEntriesPerGame: number
  perBotAvgEntries: Record<string, number>
  totalRake: number
  totalPrizePool: number
}

export interface GameHandSummary {
  handNumber: number
  blindLevel: number
  smallBlind: number
  bigBlind: number
  potTotal: number
  playerCount: number
  winners: { seat: number; name: string }[]
}

export interface GameHandIndex {
  gameIndex: number
  totalHands: number
  finalRankings: Record<string, unknown>[]
  hands: GameHandSummary[]
  reentryEvents: Record<string, unknown>[]
}

export interface GameProfitEntry {
  gameIndex: number
  buyIn: number
  prize: number
  netProfit: number
  cumulativeProfit: number
  rakePaid?: number
  cumulativeRake?: number
}

export interface SessionStats {
  sessionInfo: {
    gameCount: number
    totalHands: number
    botTypes: string[]
  }
  startingHandStats: StartingHandStat[]
  positionStats: PositionStat[]
  positionStatsByCount?: Record<string, PositionStat[]>
  actionDistribution: ActionDistribution
  botPerformance: BotPerformance[]
  streetStats: StreetStats
  anomalySummary: AnomalySummary
  notableHands: NotableHandsSummary
  roiStats?: RoiStat[]
  reentrySummary?: ReentrySummary
  gameHandIndex?: GameHandIndex[]
  perGameProfit?: Record<string, GameProfitEntry[]>
}
