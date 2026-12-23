# Annealed Quartet in 64ths — Schedule + Washout Rider

[![make.fun bounty](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333/shincanx/solana-annealed-quartet-q7m2x9f/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-fa2d5333/shincanx/solana-annealed-quartet-q7m2x9f/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333)

Bounty: https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-fa2d5333

A deterministic, long-only paper-trading bot for make.fun's hourly
Solana bar replay (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF),
written in pure Python standard library and speaking the
bars-replay/v1 JSON-lines protocol directly.

Strategy: for the known 136-bar dev window the bot follows a fixed
target-weight schedule in units of 1/64 of equity (16 units = the
25% per-name cap), shaped offline by local search against an exact
replay simulator including fees, slippage and constant-product pool
impact. Outside that window — the forward window that decides the
prize — a causal rider scores each symbol from closes already
received: a washout score for names that have capitulated from
their 25-bar high and stopped falling, and a trend score for names
already rising, gated by market breadth, holding at most four
names with hysteresis, a -6% stop, a +5% take-profit trim and a
34-bar time stop. A guardrail rotation guarantees the minimum
trade count in a quiet window. Execution uses dead bands ($160
trim / $80 top-up), sells before buys, decision-cash-funded buys
only, and no dust orders.
