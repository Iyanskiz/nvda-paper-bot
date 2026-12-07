# iyanstockbot (paper money)

my momentum stock bot. it scans the whole US stock market every weekday, puts $10,000 of **paper money** into the
strongest steady uptrends on an Alpaca paper account, parks the idle part in a T-bill ETF (BIL), and sells a stock once
its trend breaks. paper only: there's no live mode, no keys for anything but Alpaca paper, nothing to switch on.

site: https://iyanstockbot.vercel.app (also https://nvda-paper-bot.vercel.app; mirror: https://iyanskiz.github.io/nvda-paper-bot/).
the old dashboard is still at `/classic/`.

## what changed this round (dec 6 2026)

- **3/4 stocks, 1/4 T-bills.** i picked a fixed 0.75x stock share (it used to be 1/2). the bot never borrows.
- **T-bill accounting fixed.** BIL's monthly payouts now get credited to the paper account, and the bot stops
  selling and rebuying BIL for no reason on swaps (it only pulls out the cash a buy actually needs).
- **decision audit.** every scan now shows where each stock dropped out, every closed trade sits in a ledger, and the
  money adds up to the cent (more below).
- **new terminal-style site**, with the old one kept at `/classic/`.
- **safer loop.** state writes are atomic, a guard restores the state if a pull ever brings back an older or broken
  copy, and a local `--tick` refuses to touch the real state file.

## what to expect

right now the S&P 500 is under its 200-day average, so the bot makes **no new buys** while that holds. it keeps the
stocks it has until they hit their own exit rules. so don't expect the 3/4 share to show up right away: holdings only
get resized at the next full rebalance (swaps use the new share before that).

the first real gains from this round are the boring accounting ones: T-bill payouts actually counted and no more BIL
churn eating fees.

## the 0.75x pick and the menu i picked it from

i picked it from five fixed-exposure rows in `research/exploratory/r15a.log`. **exploratory backtest, dec 6 (code not
committed first)**, mean of 20 rebalance timings, AI judge on, T-bill interest counted, today's stock list (too rosy, see
the caveat at the bottom):

| stock share | all stocks, 4y: per yr / worst drop | 600 biggest, 9y: per yr / worst drop |
|---|---|---|
| 0.4 | 34.0% / -15.9% | 19.6% / -16.3% |
| 0.5 (the old setting) | 41.9% / -19.7% | 23.9% / -20.1% |
| 0.6 | 49.9% / -23.4% | 28.2% / -23.8% |
| **0.75 (my pick, live)** | **61.9% / -28.7%** | **34.5% / -29.1%** |
| 1.0 (no borrowing) | 82.5% / -36.8% | 45.1% / -37.5% |

("worst drop" is the worst of the 20 timings, the `wDD` column.) more stocks = more return and deeper drops, pretty
much in a straight line. 0.75 is just where i'm comfortable with the drop. that's my call, not a test result.

the site compares the bot against a mix benchmark: the same stock share in the S&P 500 and the rest in BIL, rebalanced
daily. it's named from the share that really applied each day, so it reads "50/50 then 75/25 mix" once the bot starts
at 0.75 (every day before dec 7 really ran at 1/2).

## round 15: nothing beat the plain dial

round 15 tried smarter exposure rules (sizing by the picks' own swings, ladders by market calm, daily trims, holding
through jumps). nothing passed its ship rules, so the only change is the dial pick above. those ideas show on the site
as "tested in round 15 (exploratory), not shipped".

**T-bill interest counted:** the backtests now let the idle part earn BIL's return. on the old 1/2 setting that adds
about +3.5 points a year (all stocks, 4y: 38.4% to 41.9%) and +1.8 (600 biggest, 9y: 22.1% to 23.9%). same file, same
label: exploratory, `research/exploratory/r15a.log`, the "now, cash earns 0 (old math)" row vs "now".

### the exploratory folder

`research/exploratory/` holds everything that ran on dec 6 before the code was committed (r15a/r15b, the decision
script, the dip and crypto outputs), with `SHA256SUMS` so nobody can quietly edit it. some ship rules there were written
after the results were in, so none of it decides anything on its own. it's a record. the confirmation round goes to the
next round's queue.

## buy-the-dip add-on: rejected

i tested putting the idle quarter into short-term dip buys. every finalist failed the first gate on both datasets
(`research/sleeve_decision.json`), so the idle part stays in BIL. it's listed on the site as "considered".

## crypto: research only, no bot running

i tested a crypto trend bot (round c1, `research/crypto_backtest.json`, exploratory): 41 variants on Coinbase (Dec 2021
to Dec 2026) and Binance (2018 to Dec 2026), mean of 20 timings, with 0.6% fees per trade (also checked at 0.8%).
**0 of 41 passed.** even the best trend variant still lost about 4.7% a year on its worse dataset, and none kept the
average max drop at -30% or better. the 1-hour breakout version was worse.

so there's no crypto bot running. the plan was a watch-only one: it would scan public prices and log what it would do,
holding nothing, no wallet, no exchange account, no orders. it isn't built yet, and it stays watch-only unless a future
round passes its gate. the site shows the failed result and says no crypto bot is running.

## the decision audit (`audit.py`)

- **funnel:** every morning scan, each stock lands in exactly one bucket: the first check it failed, vetoed by news,
  blocked (no room, bought-back ban, market trend down), or bought. the buckets add up to the stocks analyzed.
- **12 checks as a chain:** enough history, uptrend, above its 100-day average, no one-day spike, near its 52-week
  high, liquid, AI judge, news + SEC filings, no rebuy ban, market trend, rank, safety net. a stock has to pass every
  one that applies to it; failing any one is enough to drop it. the site shows the chain and where each stock fell off.
- **ledger:** every closed round trip with entry, adds, exit, why it sold and P&L. win rate always comes with the
  closed count, avg win and avg loss. the money check splits the change since start into realized, unrealized, T-bill
  payouts, BIL drift and fees, and the leftover has to stay under $1.
- `research/audit_check.py` checks all of it against the state.

## the rules (`scanner.py`)

1. each weekday morning pull all ~7,000 NYSE/Nasdaq/AMEX stocks from Nasdaq; keep ~2,100 real companies ($2B+ market
   cap, $5+ price).
2. rank by how fast and how steadily each climbed over 90 trading days (Clenow: regression slope x R^2). an AI judge
   (a small return model, `judge.py`) blocks the 20% of passing stocks it rates worst.
3. filters: above the 100-day average, within 25% of the 52-week high, no 25%+ one-day jumps, $50M+ traded a day.
4. buy the top 7, sized by trend strength (max 35% in one stock), only while the S&P 500 is above its 200-day average.
5. sell the morning after a holding closes below its 100-day average, and don't buy it back for 90 days. full rebalance
   every 4 weeks. between rebalances a holding that falls out of the top 21 gets swapped for the strongest one not held.
6. **safety net:** sell right away if a holding falls 25% under its best close since buying (then a 90-day ban).
7. decide after the close, trade at the next open. checks every 30 seconds during market hours.
8. **stock share:** a fixed 3/4 in stocks, 1/4 in BIL. no borrowing.
9. **news:** `news.py` reads Yahoo/Nasdaq/Google headlines and SEC EDGAR filings for holdings and the next candidates.
   serious red flags block buys and sell holdings; warnings block buys and sell only if the price confirms.

the AI judge is weak and i show it that way. walk-forward, its scores' rank correlation with next-month returns
was +0.021 (all stocks) and +0.023 (600 biggest) (`research/judge_rebuild.log`). rejected ideas from older rounds and
their numbers are in `research/r9.log` to `r14.log` and on the How it works tab.

## the site

- `dashboard.html` + `web/` is the new terminal-style site (Portfolio, Simulator, Backtest, Crypto, How it works).
  `site_build.py` copies it into `docs/web/<build id>/` and also writes `docs/classic/` and `docs/research/`.
- `classic.html` is the old dashboard, served at `/classic/`.
- every asset path is relative, so the same build works on GitHub Pages (`/nvda-paper-bot/`) and the Vercel root.
- live data comes from `vercel/api/live.js` first (it reads the `data` branch), then the data branch directly, then the
  local file.
- search finds any stock (`vercel/api/stock.js` proxies Yahoo) and shows the bot's view of it from `universe.json`.

### local preview

```
.venv/Scripts/python scanner.py --site        # builds docs/ from the current state
.venv/Scripts/python serve_docs.py            # the built site at http://[::1]:8800/
.venv/Scripts/python serve_docs.py --dev      # straight from dashboard.html / web/, data from docs/
```

add `?local` to the URL to read `docs/scanner.json` instead of the live data, and `?audit` to see the audit checks bar.
`/classic/?local` works too.

### pre-commit hook

run this once:

```
git config core.hooksPath .githooks
```

it stops me from committing a locally changed `scanner_state.json` or `judge_model.txt`, edits to
`research/exploratory/`, and leftover merge conflict markers.

## running it

```
pip install numpy pandas
python scanner.py --scan            # today's ranking
python scanner.py --backtest        # backtest
python scanner.py --build-static    # backtest + simulator data for the site (docs/static)
```

`python scanner.py --tick` only runs in GitHub Actions, or with `ISB_STATE` pointing at a copy of the state.

## cloud

`.github/workflows/trader.yml` runs `.github/scripts/trade_loop.sh`: one job at a time runs `python scanner.py --tick`
every 30 seconds during market hours, idles otherwise, and starts its own next run before GitHub's 6-hour cap. it saves
`scanner_state.json` to `main` and pushes the live numbers to the `data` branch. `site.yml` rebuilds the site.

`broker.py` copies the paper portfolio into an Alpaca **paper** account in the same proportions (repo secrets
`ALPACA_KEY_ID` / `ALPACA_SECRET_KEY`, optional `ALPACA_MAX_EXPOSURE`). it's locked to paper.

## penny-stock bot (standby, not running)

`penny.py` / `penny_data.py` test day-trading strategies on stocks under $5. every one lost money or about broke even
after costs, so it's parked.

## the caveat

every backtest here uses today's list of stocks, which leaves out companies that collapsed, so they're too rosy. and the
more ideas i test on the same history, the more likely one looks good by luck. that's why the exploratory runs don't
decide anything, why i read the mean of 20 timings and the worst drop instead of the best run, and why the live paper
record is what counts.

`bot.py` holds the shared data helpers (Yahoo prices, indicators, times) and the retired NVDA bot code.
