"""命令行分析（不经网页），便于调试和回归测试。

    python -m weiyu.cli test-videos/高远球测试视频.mp4 --technique clear --hand right --out report.json
"""

from __future__ import annotations

import argparse
import json
import sys

from .analyzer import TECHNIQUES, analyze
from .errors import AnalysisError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="微羽：分析一段羽毛球动作视频")
    ap.add_argument("video")
    ap.add_argument("--technique", choices=list(TECHNIQUES), required=True,
                    help="clear=高远球 smash=杀球 serve=正手发高远球")
    ap.add_argument("--hand", choices=["right", "left"], default="right")
    ap.add_argument("--out", help="把完整报告（含关键帧图片）写入这个 JSON 文件")
    args = ap.parse_args(argv)
    try:
        r = analyze(args.video, args.technique, args.hand)
    except AnalysisError as e:
        print(f"分析失败：{e.message}", file=sys.stderr)
        return 1
    print(f"{r['technique_name']}｜{r['hand_name']}｜综合 {r['overall_score']} 分（{r['grade']}）"
          f"｜检出 {r['hit_count']} 拍｜姿态覆盖率 {r['coverage'] * 100:.0f}%｜用时 {r['elapsed']} 秒")
    for h in r["hits"]:
        print(f"\n第 {h['index']} 拍（{h['time']} 秒）{h['score']} 分")
        for m in h["metrics"]:
            print(f"  {m['name']:<8} {m['display']:>8}  {m['score']:>3} 分  {m['text']}")
    if r["advice"]:
        print("\n改进建议：")
        for a in r["advice"]:
            print(f"  - {a['metric']}：{a['text']}")
    for n in r["notes"]:
        print(f"注：{n}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
