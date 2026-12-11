import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Perpetual futures funding backtest")
    parser.add_argument("command", choices=("liquidity", "report"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/liquidity"))
    parser.add_argument("--result-dir", type=Path, default=Path("results/liquidity"))
    parser.add_argument("--pdf", type=Path, default=Path("docs/whitepaper.pdf"))
    args = parser.parse_args()
    if args.command == "liquidity":
        from .liquidity import experiment

        experiment(args.data_dir, args.result_dir)
    else:
        from .liquidity_report import render

        args.pdf.parent.mkdir(parents=True, exist_ok=True)
        render(args.result_dir, args.pdf)


if __name__ == "__main__":
    main()
