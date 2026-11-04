from __future__ import annotations


def interval_kwargs(spec: str) -> dict[str, int]:
    spec = spec.strip().lower()
    if len(spec) < 2 or not spec[:-1].isdigit():
        raise ValueError("interval must look like 30m, 2h or 1d")
    amount = int(spec[:-1])
    unit = spec[-1]
    if unit == "m":
        return {"minutes": amount}
    if unit == "h":
        return {"hours": amount}
    if unit == "d":
        return {"days": amount}
    raise ValueError(f"unsupported interval unit: {unit}")


def start_schedule(spec: str, callback) -> object:
    from apscheduler.schedulers.blocking import BlockingScheduler

    scheduler = BlockingScheduler()
    scheduler.add_job(callback, "interval", **interval_kwargs(spec))
    scheduler.start()
    return scheduler
