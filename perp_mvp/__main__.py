import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Perpetual futures funding backtest")
    parser.add_argument("command", choices=("liquidity", "report", "entry-comparison"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/liquidity"))
    parser.add_argument("--holdout-data-dir", type=Path, default=Path("holdout/data"))
    parser.add_argument("--result-dir", type=Path)
    parser.add_argument("--entry-results-dir", type=Path, default=Path("results/entry_comparison"))
    parser.add_argument("--pdf", type=Path, default=Path("docs/whitepaper.pdf"))
    args = parser.parse_args()
    if args.command == "liquidity":
        from .liquidity import experiment

        experiment(args.data_dir, args.result_dir or Path("results/liquidity"))
    elif args.command == "entry-comparison":
        from .entry_comparison import compare

        compare(args.data_dir, args.holdout_data_dir,
                args.result_dir or Path("results/entry_comparison"))
    else:
        from .liquidity_report import render

        args.pdf.parent.mkdir(parents=True, exist_ok=True)
        render(args.result_dir or Path("results/liquidity"), args.pdf, args.entry_results_dir)


if __name__ == "__main__":
    main()
