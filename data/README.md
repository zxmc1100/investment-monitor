# data/ — the market universe

Nothing here is about your portfolio: your trades live in `input/` (gitignored), the terminal's caches in
`local/` (gitignored). These files describe the *market* the terminal looks things up in.

## `data/universe/`

| file | tracked | what it is |
|------|---------|------------|
| `universe_meta.csv` | ❌ private | not in the repo (built from a paid source): where it exists, the Trade-Republic-tradeable stock universe, one row per name: ticker (Yahoo), name, sector, country, isin, currency, `delisting_date` / `exit_reason` (blank = live), med_turnover (median daily EUR turnover). |
| `sector_map.json` | ✅ | ticker → sector, from Yahoo profiles. |
| `lstc_universe.csv` | ❌ generated | Lang & Schwarz's stock list (isin, wkn, name, country, lstc_id, spread_bps) — written by `python -m monitor universe refresh`. When it exists it **is** the list; its bid/ask spread ranks liquidity. |
| `lstc_isins.json` | ❌ generated | WKN → ISIN, the refresh's cache of L&S's search. |
| `tr_universe.csv`, `tr_ticker_map.json` | ❌ optional | an older Trade Republic list (isin, name, country) and the ISIN → Yahoo ticker map (the refresh extends it). Without `lstc_universe.csv`, the lookup lists `tr_universe.csv`'s names and takes turnover and exits from `universe_meta.csv`. |

### `python -m monitor universe refresh [--max-asks N]`

Trade Republic routes its orders to Lang & Schwarz Exchange, whose public site lists every stock it quotes (a few
more than Trade Republic offers). The refresh reads that list (~117 pages), asks L&S's search for each new WKN's
ISIN and Yahoo for each new ISIN's ticker — paced, cached, resumable (Ctrl-C and run it again); the first run asks
several thousand questions, a second apart (hours), later ones only the new listings. If L&S refuses (HTTP 403 — it
blocked a run of ~7,300 quick questions once), the run stops asking, keeps its answers and says so: run it again later. A list under 90 % of the one before is
refused, so a broken page never shrinks your universe. Run it when you like — the list changes slowly.

What reads them: the security lookup (`WATCH <name>`, a ticker typed on the command bar, `SEC <ticker>` for
any tradeable name), MKT's movers (the `LIQUID_N` most liquid live names: the tightest L&S spread, else the highest
`med_turnover`) and the names, sectors and countries of new holdings. With none of the files the lookup is empty,
never an error. MKT's GAINERS / LOSERS take each name's day % from L&S's quotes (every 5 minutes, evenings and
weekends too, in EUR) whenever L&S answers; 5D and VOL× stay Yahoo's.

Anything else in `data/` is ignored by git (`.gitignore`): it is generated on your machine.
