<p align="center">
  <img src="https://img.shields.io/badge/poker-analysis-red?style=for-the-badge&logo=data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI+PHBhdGggZmlsbD0id2hpdGUiIGQ9Ik0xMiAyQzYuNDggMiAyIDYuNDggMiAxMnM0LjQ4IDEwIDEwIDEwIDEwLTQuNDggMTAtMTBTMTcuNTIgMiAxMiAyeiIvPjwvc3ZnPg==" alt="Poker Analysis" />
  <img src="https://img.shields.io/badge/python-3.12+-blue?style=for-the-badge&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/react-18-61DAFB?style=for-the-badge&logo=react&logoColor=black" alt="React" />
  <img src="https://img.shields.io/badge/fastapi-0.104+-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/license-MIT-green?style=for-the-badge" alt="License" />
</p>

<h1 align="center">Poker Analysis</h1>

<p align="center">
  <strong>Simulate, analyze, and visualize poker strategies with AI bots</strong>
</p>

<p align="center">
  A full-stack poker simulation platform that pits diverse AI bots against each other <br/>
  in No-Limit Texas Hold'em — then surfaces deep statistical insights.
</p>

---

## Overview

**Poker Analysis** is an end-to-end poker research tool. Configure bot lineups, run thousands of hands in cash games or tournaments, and explore the results through an interactive dashboard.

The platform ships with **12+ bot archetypes** ranging from simple random play to CFR-trained near-optimal strategies, making it useful for studying exploitative play, GTO approximations, and everything in between.

---

## Features

### Bot Roster

| Bot | Style | Description |
|-----|-------|-------------|
| **Pro (Fox)** | Balanced | Position-aware, outs-based equity, opponent profiling |
| **CFR / CFR2** | GTO | Counterfactual Regret Minimization trained strategies |
| **MCTS** | Search | Monte Carlo Tree Search decision-making |
| **LAG (Shark)** | Loose-Aggressive | Heavy bluffing, 3-bet light, steal attempts |
| **Tight** | TAG | Premium hands, disciplined postflop |
| **Aggressive** | Hyper-Aggro | Max pressure, frequent overbets |
| **Maniac (Bomb)** | Ultra-Aggro | Raises everything, frequent all-ins |
| **Nit (Turtle)** | Ultra-Tight | Top 10% range, never bluffs |
| **Station (Fish)** | Calling | Calls everything, never folds with showdown value |
| **Passive (Rock)** | Passive | Limps/calls, only raises premium |
| **Overplay (Whale)** | Overvalue | Triple barrels, never folds top pair |
| **Random** | Random | Fully random valid actions |

### Simulation Engine

- **Cash games** and **tournaments** (with ICM support)
- Configurable blind structures, rake, and stack depths
- Memory-guarded execution for large batch runs
- Deterministic replay with seed control

### CFR Solver

- Card abstraction and hand bucketing
- Real-time subgame solving
- Precomputed strategy caching
- Board texture analysis

### Analytics Dashboard

- Hand win-rate tables and position profit charts
- Bot comparison and ROI tracking
- Anomaly detection and notable hand replay
- Session browsing with profit timelines

---

## Architecture

```
analysis/
├── backend/                  # Python / FastAPI
│   ├── main.py               # App entry point
│   ├── config.py             # CORS & environment config
│   ├── api/routes/           # REST endpoints
│   │   ├── simulation.py     # Run simulations
│   │   ├── stats.py          # Query results
│   │   └── arena.py          # Bot arena matches
│   └── core/
│       ├── engine/           # Game state, deck, hand evaluator
│       ├── bots/             # 12+ bot implementations
│       ├── solver/           # CFR trainer, range manager
│       ├── simulation/       # Cash game & tournament runners
│       └── analysis/         # Stats aggregation & analyzer
└── frontend/                 # React + TypeScript + Vite
    └── src/
        ├── pages/            # AnalysisPage
        ├── components/
        │   ├── Config/       # Game type, seat, blind, run config
        │   └── Stats/        # Charts, tables, replay panels
        ├── store/            # Zustand state management
        └── types/            # TypeScript interfaces
```

---

## Getting Started

### Prerequisites

- **Python** 3.12+
- **Node.js** 18+
- **npm** or **yarn**

### Backend

```bash
cd analysis/backend
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8002
```

### Frontend

```bash
cd analysis/frontend
npm install
npm run dev
```

The frontend runs on `http://localhost:5174` and the API on `http://localhost:8002`.

---

## API

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/health` | Health check |
| `POST` | `/api/simulation/...` | Start / control simulations |
| `GET` | `/api/stats/...` | Query simulation statistics |
| `POST` | `/api/arena/...` | Run bot arena matches |

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python, FastAPI, Pydantic |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS |
| State | Zustand |
| Solver | CFR, MCTS (pure Python) |

---

## License

This project is licensed under the [MIT License](LICENSE).
