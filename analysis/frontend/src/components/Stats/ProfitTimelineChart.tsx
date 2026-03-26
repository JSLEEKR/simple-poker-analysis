import { useRef, useEffect } from 'react'
import type { GameProfitEntry } from '@/types/stats'

// High-contrast, colorblind-friendly palette — every color is visually distinct
const BOT_COLORS: Record<string, string> = {
  passive: '#22C55E',    // bright green
  overplay: '#F97316',   // vivid orange
  lag: '#3B82F6',        // bright blue
  nit: '#A855F7',        // purple
  station: '#EF4444',    // red
  maniac: '#06B6D4',     // cyan
  probot: '#EC4899',     // hot pink
  cfr2: '#FACC15',       // yellow
  random: '#94A3B8',     // slate gray
  tight: '#D97706',      // amber/brown
  aggressive: '#F43F5E', // rose
  mcts: '#6366F1',       // indigo
  cfr: '#14B8A6',        // teal
}

// Dash patterns per bot for extra distinction (solid, dashed, dotted, etc.)
const BOT_DASHES: Record<string, number[]> = {
  passive: [],
  overplay: [],
  lag: [],
  nit: [8, 4],
  station: [8, 4],
  maniac: [3, 3],
  probot: [],
  cfr2: [12, 4, 3, 4],
  random: [3, 3],
  tight: [8, 4],
  aggressive: [12, 4, 3, 4],
  mcts: [3, 3],
  cfr: [8, 4],
}

// Extract bot type from player name (e.g. "Station-5" -> "station", "CFR2-6" -> "cfr2")
function extractBotType(name: string): string {
  const lower = name.toLowerCase()
  // Try exact prefix match against known types
  for (const key of Object.keys(BOT_COLORS)) {
    if (lower === key || lower.startsWith(key + '-') || lower.startsWith(key + '_')) {
      return key
    }
  }
  // Strip trailing -N or _N
  return lower.replace(/[-_]\d+$/, '')
}

// Fallback palette for unknown bot types
const FALLBACK_COLORS = ['#F472B6', '#818CF8', '#34D399', '#FB923C', '#A78BFA', '#38BDF8', '#FBBF24', '#F87171']

interface ProfitTimelineChartProps {
  perGameProfit: Record<string, GameProfitEntry[]>
}

export default function ProfitTimelineChart({ perGameProfit }: ProfitTimelineChartProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null)

  const entries = Object.entries(perGameProfit).filter(([, v]) => v.length > 0)
  if (entries.length === 0) return null

  // Sort by final cumulative profit descending
  entries.sort(
    (a, b) =>
      (b[1][b[1].length - 1]?.cumulativeProfit ?? 0) -
      (a[1][a[1].length - 1]?.cumulativeProfit ?? 0),
  )

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const dpr = window.devicePixelRatio || 1
    const rect = canvas.getBoundingClientRect()
    canvas.width = rect.width * dpr
    canvas.height = rect.height * dpr
    ctx.scale(dpr, dpr)
    const W = rect.width
    const H = rect.height

    const ml = 65, mr = 15, mt = 10, mb = 35
    const pw = W - ml - mr
    const ph = H - mt - mb

    // Find bounds
    let allMin = 0, allMax = 0, maxLen = 0
    for (const [, vals] of entries) {
      for (const v of vals) {
        if (v.cumulativeProfit < allMin) allMin = v.cumulativeProfit
        if (v.cumulativeProfit > allMax) allMax = v.cumulativeProfit
      }
      if (vals.length > maxLen) maxLen = vals.length
    }
    const yRange = allMax - allMin || 1
    allMin -= yRange * 0.05
    allMax += yRange * 0.05

    // Background
    ctx.fillStyle = '#2A3526'
    ctx.fillRect(0, 0, W, H)

    // Grid lines
    ctx.strokeStyle = 'rgba(255,255,255,0.08)'
    ctx.lineWidth = 1
    const yTicks = 5
    for (let i = 0; i <= yTicks; i++) {
      const y = mt + (ph * i) / yTicks
      ctx.beginPath()
      ctx.moveTo(ml, y)
      ctx.lineTo(ml + pw, y)
      ctx.stroke()
    }

    // Y axis labels
    ctx.fillStyle = '#999'
    ctx.font = '10px monospace'
    ctx.textAlign = 'right'
    for (let i = 0; i <= yTicks; i++) {
      const val = allMax - ((allMax - allMin) * i) / yTicks
      const y = mt + (ph * i) / yTicks
      ctx.fillText(val >= 1000 || val <= -1000 ? `${(val / 1000).toFixed(1)}k` : val.toFixed(0), ml - 5, y + 3)
    }

    // X axis labels
    ctx.textAlign = 'center'
    const xTicks = Math.min(5, maxLen)
    for (let i = 0; i <= xTicks; i++) {
      const game = Math.round((maxLen * i) / xTicks)
      const x = ml + (pw * i) / xTicks
      ctx.fillText(`G${game}`, x, H - mb + 15)
    }

    // Axis labels
    ctx.fillStyle = '#aaa'
    ctx.font = '11px sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText('Games', ml + pw / 2, H - 3)

    ctx.save()
    ctx.translate(12, mt + ph / 2)
    ctx.rotate(-Math.PI / 2)
    ctx.fillText('Cumulative Profit', 0, 0)
    ctx.restore()

    // Zero line
    if (allMin < 0 && allMax > 0) {
      const zeroY = mt + ph * (1 - (0 - allMin) / (allMax - allMin))
      ctx.strokeStyle = 'rgba(255,255,255,0.2)'
      ctx.setLineDash([4, 4])
      ctx.beginPath()
      ctx.moveTo(ml, zeroY)
      ctx.lineTo(ml + pw, zeroY)
      ctx.stroke()
      ctx.setLineDash([])
    }

    // Plot lines with distinct colors + dash patterns
    let fallbackIdx = 0
    for (const [bt, vals] of entries) {
      if (vals.length === 0) continue
      const botType = extractBotType(bt)
      const color = BOT_COLORS[botType] ?? FALLBACK_COLORS[fallbackIdx++ % FALLBACK_COLORS.length]
      const dash = BOT_DASHES[botType] ?? []
      ctx.strokeStyle = color
      ctx.lineWidth = 2.5
      ctx.globalAlpha = 0.95
      ctx.setLineDash(dash)
      ctx.beginPath()
      for (let i = 0; i < vals.length; i++) {
        const x = ml + (pw * i) / (maxLen - 1 || 1)
        const y = mt + ph * (1 - (vals[i].cumulativeProfit - allMin) / (allMax - allMin))
        if (i === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      }
      ctx.stroke()
      ctx.setLineDash([])
      ctx.globalAlpha = 1

      // End marker dot
      const lastX = ml + (pw * (vals.length - 1)) / (maxLen - 1 || 1)
      const lastY = mt + ph * (1 - (vals[vals.length - 1].cumulativeProfit - allMin) / (allMax - allMin))
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(lastX, lastY, 4, 0, Math.PI * 2)
      ctx.fill()
    }

    // Legend with colored line samples + dash patterns
    const legendX = ml + 8
    let legendY = mt + 16
    ctx.font = '11px monospace'
    fallbackIdx = 0
    for (const [bt, vals] of entries) {
      const botType = extractBotType(bt)
      const color = BOT_COLORS[botType] ?? FALLBACK_COLORS[fallbackIdx++ % FALLBACK_COLORS.length]
      const dash = BOT_DASHES[botType] ?? []
      const finalVal = vals[vals.length - 1]?.cumulativeProfit ?? 0

      // Draw line sample
      ctx.strokeStyle = color
      ctx.lineWidth = 2.5
      ctx.setLineDash(dash)
      ctx.beginPath()
      ctx.moveTo(legendX, legendY - 4)
      ctx.lineTo(legendX + 20, legendY - 4)
      ctx.stroke()
      ctx.setLineDash([])

      // Dot on line sample
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(legendX + 10, legendY - 4, 3, 0, Math.PI * 2)
      ctx.fill()

      // Label
      ctx.fillStyle = '#eee'
      ctx.textAlign = 'left'
      const sign = finalVal >= 0 ? '+' : ''
      ctx.fillText(`${bt} (${sign}${finalVal.toLocaleString()})`, legendX + 26, legendY)
      legendY += 18
    }
  }, [perGameProfit])

  return (
    <div className="bg-panel-dark rounded-lg p-4">
      <h3 className="text-text-inverse font-semibold text-sm mb-3">
        Cumulative Profit Timeline
      </h3>
      <canvas
        ref={canvasRef}
        className="w-full rounded"
        style={{ height: '400px' }}
      />
    </div>
  )
}
