"""The layout of a run's results by task, stage and shard. Standard library only."""


def unit_name(task, stage, shard=0):
    """The result directory of one task, stage and shard. A job of its own adds a suffix (evaluate.py task).
    Shard 0 carries no shard index, so a task with one shard is laid out as before sharding."""
    return f"{task}.{stage}" + (f".s{shard:02d}" if shard else "")
