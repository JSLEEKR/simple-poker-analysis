import { useState } from 'react'
import SimulationConfigPanel from '@/components/Config/SimulationConfig'
import StatsPanel from '@/components/Stats/StatsPanel'

type Tab = 'config' | 'results'

export default function AnalysisPage() {
  const [activeTab, setActiveTab] = useState<Tab>('config')
  const handleSimulationComplete = (_sessionId: string) => {
    setActiveTab('results')
  }

  const tabs: { key: Tab; label: string }[] = [
    { key: 'config', label: 'Simulation' },
    { key: 'results', label: 'Results' },
  ]

  return (
    <div className="min-h-screen bg-app-bg">
      {/* Top header */}
      <header className="bg-panel-dark border-b border-divider px-6 py-3">
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-bold text-text-inverse tracking-tight">
            Poker Analysis
          </h1>
          <div className="flex gap-1">
            {tabs.map((tab) => (
              <button
                key={tab.key}
                onClick={() => setActiveTab(tab.key)}
                className={`px-4 py-1.5 rounded text-sm font-medium transition-colors ${
                  activeTab === tab.key
                    ? 'bg-primary text-white'
                    : 'text-text-muted hover:text-text-inverse hover:bg-white/5'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* Content area */}
      <main className="max-w-7xl mx-auto px-4 py-6">
        {activeTab === 'config' ? (
          <div className="bg-panel-dark/50 rounded-xl border border-divider/30">
            <SimulationConfigPanel onComplete={handleSimulationComplete} />
          </div>
        ) : null}

        {activeTab === 'results' ? (
          <StatsPanel />
        ) : null}
      </main>
    </div>
  )
}
