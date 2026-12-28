"""停服并备份后检查旧版周期兼容性。只读，不修改或恢复规则。"""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys


def check_rules(path):
    supported = {"daily", "weekdays", "weekend", *map(str, range(7))}
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri()+"?mode=ro", uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if any(c not in supported for c, in db.execute("SELECT DISTINCT cadence FROM life_rules")):
            raise RuntimeError("包含旧版不支持的周期，保留现有数据库，禁止回退到 1.16.23。")


if __name__ == "__main__":
    check_rules(Path(sys.argv[1]))
    print("周期兼容检查通过。")
