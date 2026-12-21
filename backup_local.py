"""创建本机 SQLite 一致性快照，不读取或输出个人记录。"""
import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def snapshot(source, folder):
    source = Path(source).resolve(strict=True)
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".eva-backup-", suffix=".tmp", dir=folder)
    os.close(fd)
    work = Path(name)
    final = folder / ("eva-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + ".sqlite3")
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=3)) as original:
            original.execute("PRAGMA query_only=ON")
            with closing(sqlite3.connect(work, timeout=3)) as backup:
                original.backup(backup)
                if backup.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise RuntimeError("备份校验失败")
        with work.open("r+b") as handle:
            os.fsync(handle.fileno())
        os.replace(work, final)
        return final
    finally:
        work.unlink(missing_ok=True)


def main():
    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=root / "state" / "eva.sqlite3")
    parser.add_argument("--output-dir", type=Path, default=root / "state" / "backups")
    args = parser.parse_args()
    print(snapshot(args.db, args.output_dir))


if __name__ == "__main__":
    main()
