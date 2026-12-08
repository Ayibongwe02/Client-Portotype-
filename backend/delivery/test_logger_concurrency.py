import json
import threading
from pathlib import Path

import logger


def test_concurrent_rewrites_use_unique_temp_files(tmp_path: Path, monkeypatch):
    target = tmp_path / "signals.jsonl"
    monkeypatch.setattr(logger, "_log_path", target)
    barrier = threading.Barrier(8)
    failures = []

    def rewrite(index: int) -> None:
        try:
            barrier.wait(timeout=5)
            logger._rewrite([{"id": index}])
        except Exception as exc:
            failures.append(exc)

    threads = [threading.Thread(target=rewrite, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert failures == []
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert 0 <= rows[0]["id"] < 8
    assert list(tmp_path.glob("signals.jsonl.*.tmp")) == []
