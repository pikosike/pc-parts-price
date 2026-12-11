"""商品名から仕様（容量・型番・チップセットなど）を読み取る。

自作PCの構成（config.toml の [[builds]]）で「どの商品がその枠に入るか」を決めるのと、
容量単価（1TB・1GBあたりの価格）の計算に使う。
読み取れなかった項目・あいまいな項目（容量が2つ書いてある等）は入れない。間違って拾うより、拾わないほうを選ぶ。
"""

from __future__ import annotations

import re

from .textutil import normalize

# config.toml の where / min / max で使える項目
NUMERIC_KEYS = frozenset({"capacity_gb", "modules", "vram_gb", "watts"})
BOOLEAN_KEYS = frozenset({"sodimm"})
TEXT_KEYS = frozenset({"ddr", "interface", "cpu", "gpu", "chipset", "board_form", "grade"})
KEYS = NUMERIC_KEYS | BOOLEAN_KEYS | TEXT_KEYS

# ---- 容量 ------------------------------------------------------------------
# 「600TBW」（書き込み耐性）や「7,000MB/s」「6Gb/s」は容量ではないので、直後に英字か / が続くものは除く
_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(TB|GB)(?![A-Z/])")
# 「2枚セット」「10個入」「1TB×2」などのまとめ売り（1個あたりの容量では単価が出せない）
_PACK = re.compile(
    r"(\d+)\s*(?:枚|個|本|台|点)\s*(?:セット|組|パック|入)"
    r"|(?:セット|パック)\s*[×X*]\s*(\d+)"
    r"|(?:TB|GB)\s*[×X*]\s*(\d+)"
)

# ---- メモリ ----------------------------------------------------------------
_DDR = re.compile(r"(?<![A-Z])DDR([45])(?!\d)")  # GDDR6・LPDDR5 は除く
_PC_DDR = re.compile(r"(?<![A-Z0-9])PC([45])-\d{4,5}")
_KIT_PER_COUNT = re.compile(r"(\d+)\s*GB\s*[×X*]\s*(\d)(?!\d)")       # 16GB×2
_KIT_COUNT_PER = re.compile(r"(?<![\d.])(\d)\s*[×X*]\s*(\d+)\s*GB")    # 2x16GB
_KIT_SHEETS = re.compile(r"(\d+)\s*GB\s*(\d)\s*枚")                     # 16GB 2枚組
_MODULE_GB = {4, 8, 12, 16, 24, 32, 48, 64, 96, 128}
_MODULE_COUNTS = {1, 2, 4, 8}

# ---- CPU -------------------------------------------------------------------
_TM = r"(?:TM)?"  # 「Ryzen™」は文字の正規化で「RyzenTM」になる
_RYZEN = re.compile(rf"RYZEN{_TM}\s*([3579])\s*(?:PRO\s*)?(\d{{4}})\s*(X3D|XT|X|GT|GE|G|F)?(?![A-Z0-9])")
_CORE_ULTRA = re.compile(
    rf"CORE{_TM}\s*ULTRA{_TM}\s*([3579])\s*(?:プロセッサー?\s*)?(\d{{3}})\s*(KF|K|F|T)?(?![A-Z0-9])"
)
_CORE_I = re.compile(rf"CORE{_TM}\s*I([3579])\s*(?:プロセッサー?\s*)?-?\s*(\d{{4,5}})\s*(KF|KS|K|F|T)?(?![A-Z0-9])")

# ---- グラフィックボード ----------------------------------------------------
_NVIDIA = re.compile(r"(RTX|GTX)\s*-?\s*(\d{4})(?:\s*(TI)(?![A-Z]))?(?:\s*(SUPER)(?![A-Z]))?")
_RADEON = re.compile(r"(?<![A-Z])RX\s*-?\s*(\d{4})(?:\s*(XTX|XT|GRE)(?![A-Z]))?")
_ARC = re.compile(r"(?<![A-Z])ARC\s*([AB]\d{3})(?![0-9])")
_VRAM_GB = {4, 6, 8, 10, 12, 16, 20, 24, 32}
# グラボのVRAMは32GBまで。これ以上の容量が書かれた「CPU・グラボ入りの商品」は完成品のパソコン
_PC_STORAGE_MIN_GB = 256

# ---- マザーボード -----------------------------------------------------------
_CHIPSETS = {
    "A520", "B550", "X570", "A620", "B650", "B650E", "X670", "X670E", "B840", "B850", "X870", "X870E",
    "H610", "B660", "H670", "Z690", "B760", "H770", "Z790", "H810", "B860", "Z890",
}
_CHIPSET = re.compile(r"(?<![A-Z0-9])([ABHXZ]\d{3})(E)?(M|I)?(?![0-9])")

# ---- 電源 ------------------------------------------------------------------
_WATTS = re.compile(r"(\d{3,4})\s*W(?![A-Z])")
_GRADE = re.compile(r"80\s*PLUS\s*(TITANIUM|PLATINUM|GOLD|SILVER|BRONZE)")
_GRADE_JA = {"チタン": "Titanium", "プラチナ": "Platinum", "ゴールド": "Gold", "シルバー": "Silver", "ブロンズ": "Bronze"}


def _sizes(s: str) -> set[int]:
    """文字列に書かれた容量（GB単位、1TB=1000GB）の集合。"""
    return {round(float(v) * (1000 if u == "TB" else 1)) for v, u in _SIZE.findall(s)}


def _pack_count(s: str) -> int:
    counts = [int(n) for m in _PACK.findall(s) for n in m if n]
    return max(counts, default=1)


def _memory_kit(s: str) -> tuple[int, int] | None:
    """メモリの (1枚あたりGB, 枚数)。"""
    for rx, order in ((_KIT_PER_COUNT, "pc"), (_KIT_COUNT_PER, "cp"), (_KIT_SHEETS, "pc")):
        for m in rx.finditer(s):
            a, b = int(m.group(1)), int(m.group(2))
            per, count = (a, b) if order == "pc" else (b, a)
            if per in _MODULE_GB and count in _MODULE_COUNTS:
                return per, count
    sizes = {v for v in _sizes(s) if v in _MODULE_GB}
    if len(sizes) == 1:
        return sizes.pop(), 1
    return None


def _cpu(s: str) -> str | None:
    if m := _RYZEN.search(s):
        return f"Ryzen {m.group(1)} {m.group(2)}{m.group(3) or ''}"
    if m := _CORE_ULTRA.search(s):
        return f"Core Ultra {m.group(1)} {m.group(2)}{m.group(3) or ''}"
    if m := _CORE_I.search(s):
        return f"Core i{m.group(1)}-{m.group(2)}{m.group(3) or ''}"
    return None


def _gpu(s: str) -> str | None:
    if m := _NVIDIA.search(s):
        out = f"{m.group(1)} {m.group(2)}"
        if m.group(3):
            out += " Ti"
        if m.group(4):
            out += " SUPER"
        return out
    if m := _RADEON.search(s):
        return f"RX {m.group(1)}" + (f" {m.group(2)}" if m.group(2) else "")
    if m := _ARC.search(s):
        return f"Arc {m.group(1)}"
    return None


def _chipset(s: str) -> tuple[str, str | None] | None:
    """(チップセット, 型番の末尾から分かるフォームファクター)。"""
    for m in _CHIPSET.finditer(s):
        base, e, suffix = m.group(1), m.group(2), m.group(3)
        if e and base + "E" in _CHIPSETS:
            chip = base + "E"
        elif base in _CHIPSETS:
            chip = base
        else:
            continue
        return chip, {"M": "MicroATX", "I": "Mini-ITX"}.get(suffix or "")
    return None


def _board_form(s: str, hint: str | None) -> str | None:
    flat = s.replace(" ", "").replace("-", "")
    if "EATX" in flat:
        return "E-ATX"
    if "MINIITX" in flat or re.search(r"(?<![A-Z])ITX", flat):
        return "Mini-ITX"
    if "MICROATX" in flat or "MATX" in flat:
        return "MicroATX"
    if hint:
        return hint
    if "ATX" in flat:
        return "ATX"
    return None


def parse(name: str) -> dict:
    """商品名から読み取れた仕様を辞書で返す（読み取れない項目は入れない）。"""
    s = normalize(name).upper()
    spec: dict = {}

    ddr = None
    if m := _DDR.search(s):
        ddr = f"DDR{m.group(1)}"
    elif m := _PC_DDR.search(s):
        ddr = f"DDR{m.group(1)}"
    if ddr:
        spec["ddr"] = ddr
        spec["sodimm"] = any(w in s for w in ("SO-DIMM", "SODIMM", "SO DIMM", "ノート"))

    cpu, gpu = _cpu(s), _gpu(s)
    # 完成品のパソコン（CPUとグラボが並ぶ、またはSSDなどの大きな容量が書かれている）は部品ではない
    if (cpu and gpu) or ((cpu or gpu) and max(_sizes(s), default=0) >= _PC_STORAGE_MIN_GB):
        return {}
    chip = None if gpu else _chipset(s)
    if cpu and chip and "マザーボード" in s:
        cpu = None  # CPUとマザーボードのセット品、またはCPU名を書いたマザーボード
    elif cpu:
        chip = None

    if cpu:
        spec["cpu"] = cpu
    if gpu:
        spec["gpu"] = gpu
        vram = {v for v in _sizes(s) if v in _VRAM_GB}
        if len(vram) == 1:
            spec["vram_gb"] = vram.pop()
    if chip:
        spec["chipset"] = chip[0]
        form = _board_form(s, chip[1])
        if form:
            spec["board_form"] = form

    # 容量: メモリは「合計容量と枚数」、それ以外（SSD・HDD・microSD）は1つだけ書かれた容量
    if ddr and not chip and not cpu:
        kit = _memory_kit(s)
        if kit:
            per, count = kit
            spec["capacity_gb"] = per * count
            spec["modules"] = count
    elif not (cpu or gpu or chip):
        sizes = _sizes(s)
        if len(sizes) == 1 and _pack_count(s) == 1:
            spec["capacity_gb"] = sizes.pop()

    if not (cpu or gpu or chip or ddr) and ("capacity_gb" in spec or "SSD" in s):
        flat = s.replace(" ", "").replace("-", "")
        if "NVME" in flat or "PCIE" in flat:
            spec["interface"] = "NVMe"
        elif "SATA" in flat:
            spec["interface"] = "SATA"

    # 電源の容量。「12V-2x6（600W）対応」のような併記があっても、本体の定格がいちばん大きい
    watts = [int(w) for w in _WATTS.findall(s) if 300 <= int(w) <= 2500]
    if watts:
        spec["watts"] = max(watts)
    if m := _GRADE.search(s.replace("+", "PLUS").replace("PLUSPLUS", "PLUS")):
        spec["grade"] = m.group(1).capitalize()
    else:
        for ja, grade in _GRADE_JA.items():
            if "80PLUS" in s.replace(" ", "") and ja in s:
                spec["grade"] = grade
                break
    return spec


# ---------------------------------------------------------------------------
# 条件との照合
# ---------------------------------------------------------------------------

def text_key(value) -> str:
    """表記ゆれを吸収した比較用の文字列（空白・ハイフンを除き、大文字小文字を区別しない）。"""
    return re.sub(r"[\s\-_]", "", normalize(str(value))).casefold()


def matches(spec: dict, where: dict, minimum: dict | None = None, maximum: dict | None = None) -> bool:
    """仕様が条件をすべて満たすか。where の値は「どれか1つに一致すればよい」候補のタプル。"""
    for key, allowed in where.items():
        if key not in spec:
            return False
        value = spec[key]
        if key in TEXT_KEYS:
            if text_key(value) not in {text_key(a) for a in allowed}:
                return False
        elif value not in allowed or isinstance(value, bool) != isinstance(allowed[0], bool):
            return False
    for key, low in (minimum or {}).items():
        if key not in spec or spec[key] < low:
            return False
    for key, high in (maximum or {}).items():
        if key not in spec or spec[key] > high:
            return False
    return True


def size_text(gb: int | float) -> str:
    """容量の表示（1000GB → 1TB）。"""
    if gb >= 1000:
        tb = gb / 1000
        return f"{tb:g}TB"
    return f"{gb:g}GB"
