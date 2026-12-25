"""Resolve workshop identity within one report snapshot."""
from collections import defaultdict


class Workshops:
    def __init__(self, roster, daily):
        self.names = {}
        self.aliases = defaultdict(set)
        # Q28 can carry both the old name and the stable code after a rename.
        for row in daily:
            if row.get("车间编码") and row.get("车间"):
                self.aliases[row["车间"]].add(row["车间编码"])
        for row in roster:
            code, name = self._code(row), row["车间"]
            if not code or not name or code in self.names:
                raise ValueError(f"Q03 车间编码重复或缺少标识：{code!r}")
            self.names[code] = name
            self.aliases[name].add(code)
        self.labels = {
            code: name if len(self.aliases[name]) == 1 else f"{code} · {name}"
            for code, name in self.names.items()
        }
        if len(set(self.labels.values())) != len(self.labels):
            raise ValueError("车间显示名冲突")

    def _code(self, row):
        code = row.get("车间编码")
        if not code:
            name = row.get("车间")
            matches = self.aliases.get(name, ())
            if len(matches) != 1:
                raise ValueError(f"车间名称无法唯一关联：{name!r}，请提供车间编码")
            code, = matches
        return code

    def resolve(self, row):
        code = self._code(row)
        if code not in self.labels:
            raise ValueError(f"车间编码 {code!r} 不在 Q03 中")
        if row.get("车间编码") and ("车间" not in row or row["车间"] == self.labels[code]):
            return row
        return {**row, "车间编码": code, "车间": self.labels[code]}

    def rows(self, rows, *, unique=False):
        result = [self.resolve(row) for row in rows]
        if unique and len({r["车间编码"] for r in result}) != len(result):
            raise ValueError("车间汇总包含重复编码")
        return result
