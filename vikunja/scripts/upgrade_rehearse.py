"""隔离升级与回滚，默认仅输出计划。"""

from _maintenance import main

if __name__ == "__main__":
    raise SystemExit(main(lab=True))
