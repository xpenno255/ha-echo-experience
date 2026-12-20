"""Read one Echo room's bounded diagnostics through the HA admin socket."""

import argparse
from collections import Counter
from datetime import UTC, datetime
from statistics import median


def report(data, after=0):
    rows = [row for row in data["recent"] if row["seq"] > after]
    counts = data["counts"]
    room = data.get("area", "kitchen").replace("_", " ").capitalize()
    yield (
        f"{room} pilot enabled={data['enabled']} household_readings={data['household_readings']}"
        f" local_playback={data.get('local_playback', False)}"
    )
    yield "Since reload  " + "  ".join(f"{k}={v}" for k, v in counts.items())
    if after > sum(counts.values()):
        yield "The sequence has reset. Check the integration reload time."
    if not rows:
        yield "No matching turns."
        return
    if rows[0]["seq"] > after + 1:
        yield f"Showing available turns from #{rows[0]['seq']}."
    for route, field, label in (
        ("direct", "ms", "Local answers and actions"),
        ("direct", "dispatch_ms", "Action dispatch"),
        ("fallback", "ms", "Local fallback decision"),
        ("fallback", "reply_ms", "Observed fallback reply"),
    ):
        values = [r[field] for r in rows if r["route"] == route and field in r]
        if values:
            yield f"{label}  n={len(values)}  median={median(values):.2f} ms  max={max(values):.2f} ms"
    reasons = Counter(r["reason"] for r in rows if r["route"] == "fallback")
    if reasons:
        yield "Fallbacks  " + "  ".join(f"{k}={v}" for k, v in reasons.most_common())
        yield "Fallback tools  " + "  ".join(
            f"{key}={sum(r.get(key, 0) for r in rows)}"
            for key in ("tool_calls", "failed_tool_calls", "repeated_tool_calls")
        )
    yield "Seq    UTC                  Route    Intent                  Reason              Local ms  Reply ms/status"
    for row in rows:
        when = datetime.fromtimestamp(row["timestamp"], UTC).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        reply = row.get("reply_ms", row.get("reply", "-"))
        yield (
            f"{row['seq']:<6} {when}  {row['route']:<8} {row['intent']:<23} "
            f"{row['reason']:<19} {row['ms']:>8.2f}  {reply}"
        )
        for music in row.get("music", []):
            yield "    Music  " + "  ".join(f"{k}={v}" for k, v in music.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="echo_show_8", help="Echo profile ID")
    parser.add_argument(
        "--after", type=int, default=0, help="Exclude sequence numbers up to this one"
    )
    args = parser.parse_args()
    from ha_client import commands

    data = commands(
        {"type": "echo_experience/kitchen_nlu", "device": args.device, "limit": 256}
    )[0]
    for line in report(data, args.after):
        print(line)


if __name__ == "__main__":
    main()
