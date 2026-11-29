"""
审计排列五历史数据的「休市/期号日历」结构（只读，零写盘）。

目标：
1. 从 pl5_processed.csv 的 (period, date) 映射，找出所有「日期空档」(连续两期日期间隔 > 1 天)，
   即休市区间；输出每个空档的起止日期、跨度天数、归属(春节/国庆/其他)。
2. 验证期号连续性：相邻期号是否严格 +1（含跨年边界——若期号每年重置，则 int(latest)+1 在
   跨年会算错，这是 next_period 的潜在 BUG，必须查清）。
3. 统计每年休市总天数，核对用户所述「全年 14 天：春节 10 天 + 国庆 4 天」。
4. 输出「期号↔日期」日历表（最近若干期 + 每个休市区间前后各一期），供 H 闸门设计。

输出全部 print 到 stdout，不改动任何生产文件。
"""
from datetime import timedelta
from pathlib import Path

import pandas as pd

CSV = Path(r"F:\PL5\data\processed\pl5_processed.csv")

ONE_DAY = timedelta(days=1)


def parse_period(p: str):
    """period 形如 2004001。返回 (year, seq)。"""
    p = str(p).strip()
    yr = int(p[:4])
    seq = int(p[4:])
    return yr, seq


def main():
    df = pd.read_csv(CSV, dtype={"period": str})
    df["date"] = pd.to_datetime(df["date"]).dt.date
    df = df.sort_values("date").reset_index(drop=True)

    n = len(df)
    print(f"== 总记录数: {n}")
    print(f"== 最早: period={df.iloc[0]['period']} date={df.iloc[0]['date']}")
    print(f"== 最晚: period={df.iloc[-1]['period']} date={df.iloc[-1]['date']}")

    # ---- 1. 期号跨年连续性检查 ----
    print("\n== [A] 期号连续性 / 跨年边界 ==")
    year_seq = {}  # year -> (min_seq, max_seq, first_period, last_period, count)
    breaks = []    # 相邻期号不连续的位置
    prev_yr, prev_seq = parse_period(df.iloc[0]["period"])
    year_seq[prev_yr] = [prev_seq, prev_seq, df.iloc[0]["period"], df.iloc[0]["period"], 1]
    for i in range(1, n):
        yr, seq = parse_period(df.iloc[i]["period"])
        rec = year_seq.setdefault(yr, [seq, seq, df.iloc[i]["period"], df.iloc[i]["period"], 0])
        rec[0] = min(rec[0], seq)
        rec[1] = max(rec[1], seq)
        rec[2] = min(rec[2], df.iloc[i]["period"])
        rec[3] = max(rec[3], df.iloc[i]["period"])
        rec[4] += 1
        # 检查是否 +1 连续（同年内）
        if yr == prev_yr:
            if seq != prev_seq + 1:
                breaks.append((i, df.iloc[i - 1]["period"], df.iloc[i]["period"],
                               df.iloc[i - 1]["date"], df.iloc[i]["date"]))
        prev_yr, prev_seq = yr, seq

    print(f"  跨年/中断断点 (相邻期号非 +1): {len(breaks)} 处")
    for b in breaks[:40]:
        i, p0, p1, d0, d1 = b
        print(f"    idx={i} {p0}({d0}) -> {p1}({d1})  Δdate={(d1 - d0).days}d")

    # 每年期号范围
    print("\n  各年期号范围 (year: min_seq~max_seq, first~last, count):")
    for yr in sorted(year_seq):
        lo, hi, fp, lp, cnt = year_seq[yr]
        print(f"    {yr}: {fp} ~ {lp}  (seq {lo}~{hi}, 共 {cnt} 期)")

    # ---- 2. 休市区间（日期空档）----
    print("\n== [B] 休市区间 (连续两期日期间隔 > 1 天) ==")
    gaps = []
    for i in range(1, n):
        d0 = df.iloc[i - 1]["date"]
        d1 = df.iloc[i]["date"]
        delta = (d1 - d0).days
        if delta > 1:
            # 空档天数 = delta - 1（两期之间的非开奖日）
            gap_days = delta - 1
            gaps.append({
                "after_period": df.iloc[i - 1]["period"],
                "after_date": d0,
                "before_period": df.iloc[i]["period"],
                "before_date": d1,
                "gap_days": gap_days,
                "cal_year": d1.year,
            })

    print(f"  休市区间总数: {len(gaps)}")
    susp_by_year = {}
    for g in gaps:
        cls = classify(g["after_date"], g["before_date"], g["gap_days"])
        susp_by_year.setdefault(g["cal_year"], 0)
        susp_by_year[g["cal_year"]] += g["gap_days"]
        print(f"    {g['after_period']}({g['after_date']}) --[{g['gap_days']}天休市]--> "
              f"{g['before_period']}({g['before_date']})  归类={cls}")

    print("\n  每年休市总天数:")
    for yr in sorted(susp_by_year):
        print(f"    {yr}: {susp_by_year[yr]} 天")

    # ---- 3. 最近 3 个完整年的休市明细（核对 14 天规律）----
    print("\n== [C] 休市明细（按区间列出，验证春节10天/国庆4天）==")
    for g in gaps:
        cls = classify(g["after_date"], g["before_date"], g["gap_days"])
        # 列出空档内的具体日期
        cur = g["after_date"] + ONE_DAY
        off_dates = []
        while cur < g["before_date"]:
            off_dates.append(cur)
            cur += ONE_DAY
        print(f"  {cls}: {g['after_date']}→{g['before_date']} 休市 {g['gap_days']}天: "
              f"{[str(d) for d in off_dates]}")


def classify(after_date, before_date, gap_days):
    """粗分类休市归属：春节(1-2月)/国庆(10月)/其他。"""
    # 空档跨越的月份
    months = set()
    cur = after_date + ONE_DAY
    while cur < before_date:
        months.add(cur.month)
        cur += ONE_DAY
    if 1 in months or 2 in months:
        return "春节"
    if 10 in months:
        return "国庆"
    return f"其他({sorted(months)})"


if __name__ == "__main__":
    main()
