# Межбиржевой арбитраж ставок финансирования

Историческая симуляция хеджированных пар бессрочных фьючерсов BTC и AIO на Binance и Bybit, DAM на Binance и Gate. Объём входа ограничен 5% среднего минутного оборота менее ликвидной площадки за предыдущие 24 часа. Выход порциями начинается через 24 часа. Сравниваются сигнал funding без фильтра базиса, сигнал с фильтром, статическая пара и размещение USDT в Aave V3 Ethereum.

[Отчёт](docs/whitepaper.pdf) · [Основные результаты](results/liquidity/summary.csv) · [Правила исполнения](results/execution_comparison/summary.csv) · [Отложенная проверка](holdout/results/summary.csv)

## Воспроизведение

Нужен Python 3.12. После установки зависимостей все расчёты ниже работают на включённых данных.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m perp_mvp liquidity
python -m perp_mvp report
python compare_executions.py
python holdout/run_holdout.py
```

В основных результатах IV квартал 2025 и I квартал 2026 использованы при выборе правила исполнения. Во II квартале 2026 правила зафиксированы. При поправке 3 б. п. на исполнение BTC и AIO дали 0 USDT, DAM дал +0,445 USDT до прекращения торгов на Binance.

Источники и контрольные суммы исходных ответов находятся в `data/liquidity/source_hashes.json` и `holdout/data/source_hashes.json`. Для учёта комиссий, реализованного PnL и funding используется [fractal-defi](https://github.com/Logarithm-Labs/fractal-defi).
