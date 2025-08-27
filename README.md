## Polygon Arbitrage Bot (QuickSwap <-> SushiSwap)

### Features
- Scans price differences between QuickSwap and SushiSwap on Polygon
- Simulates profit including gas costs
- Optional live trading (requires wallet and approvals)
- Telegram notifications

### Requirements
- Python 3.10+
- A Polygon RPC endpoint (public RPCs are preconfigured)

### Setup
1) Copy env and configure
```bash
cp .env.example .env
# edit .env with your values
```

2) Install dependencies (creates a venv automatically)
```bash
pip install -r requirements.txt
```

3) Run in test (no-trade) mode
```bash
python arbitrage_bot_V4.py
```

4) Enable live trading
- Set TEST_MODE=false in `.env`
- Provide `PRIVATE_KEY` and `WALLET_ADDRESS`

### Notes
- ABI files: `erc20.abi`, `router.abi`, `factory.abi` must exist in project root.
- Gas and price estimates are approximations; adjust thresholds in `.env`.
