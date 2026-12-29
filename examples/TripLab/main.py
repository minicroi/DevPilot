"""根据目的地和旅行天数估算单人费用。"""
import argparse

# 示例价格，单位为元
RATES = {"成都": 260, "杭州": 320, "上海": 420}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--city", required=True, choices=RATES, help="目的地")
    parser.add_argument("--days", required=True, type=int, help="旅行天数（1 到 30）")
    args = parser.parse_args()
    if not 1 <= args.days <= 30:
        parser.error("旅行天数必须在 1 到 30 之间")

    lodging = RATES[args.city] * (args.days - 1)
    meals = 100 * args.days
    transit = 40 * args.days
    print(f"{args.city} · {args.days} 天 {args.days - 1} 晚")
    print(f"住宿 {lodging} 元，餐饮 {meals} 元，市内交通 {transit} 元")
    print(f"单人合计 {lodging + meals + transit} 元（不含往返大交通）")


if __name__ == "__main__":
    main()
