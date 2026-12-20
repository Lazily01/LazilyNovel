"""规范名选择与组映射（自 alias_resolver 拆分）。"""

from __future__ import annotations  # PEP 563: 注解延迟求值(拆包模块防漏导)
from src.services import name_authority

from .union_find import _UnionFind


_CANONICAL_BLOCKLIST = frozenset({
    # Generic pronouns/references — should never be canonical names
    "他", "她", "此人", "对方", "那人", "此子", "本人", "在下", "老夫", "老奴",
    "男子", "女子", "年轻人", "年轻男子", "青年", "青年男子", "中年人",
    # Generic titles — refer to different people in different contexts
    "前辈", "道友", "小友", "阁下", "大人", "主人", "夫君", "师傅", "为师",
    "弟子", "师兄", "师弟", "师姐", "师妹", "晚辈", "小徒",
    "小子", "公子", "少爷", "大爷", "仁兄", "兄台", "大哥", "小兄弟",
    "神医", "仙师", "圣子", "长老", "大长老", "队长", "领队",
    # Generic descriptions — describe appearance, not identity
    "异族人", "外族人", "人族修士", "人族小子", "人族男修",
    "青袍人", "青袍男子", "青袍修士", "青袍青年", "青袍年轻人",
    "蓝衣青年", "黑脸大汉", "青衫人", "青衫青年", "青衫男子", "青衫儒生",
    "青袍化身", "青色人影", "带翅男子", "金色人影", "银色巨鹏",
    "煞星", "穷亲戚", "土包子", "乡巴佬", "毛头小子", "黄毛小子",
    "救命恩人", "分魂", "本体", "化身", "人形",
})

# Surname + title suffixes that form address terms, not actual names.
# E.g., 韩大夫 = "Doctor Han" is a title, not a real name like 韩立.
_TITLE_SUFFIXES = frozenset({
    "大夫", "神医", "仙师", "大人", "长老", "大长老", "前辈", "道友",
    "小友", "师弟", "师兄", "师叔", "师伯", "师侄", "天尊", "老祖",
    "兄弟", "老弟", "公子", "少爷", "施主", "先生", "世侄", "世兄",
    "贤侄", "贤弟", "领队", "大哥", "小子", "某", "小哥", "小贼",
    "小大夫", "兄", "姐", "妹",
})


# Patterns that indicate a nickname (绰号), courtesy name (字), or title — not a real name.
# These get a demotion factor in canonical scoring so real names win.
_NICKNAME_PATTERNS = frozenset({
    # Animal-based nicknames (水浒 style): X虎/X龙/X豹 etc.
    "虎", "龙", "豹", "蛇", "鹰", "马", "猿", "鹏", "凤", "鸠", "雕", "犬", "狼",
})

_NICKNAME_SUFFIXES = frozenset({
    # Descriptive nickname endings
    "子头", "大圣", "太保", "大王", "魔王", "旋风", "面兽",
    "天王", "太岁", "阎罗", "金刚", "罗汉", "菩萨",
    # Courtesy name / style name patterns
    "公明", "学究", "俊义",
    # Religious name forms
    "行者", "头陀", "道人", "和尚", "禅师",
})

_NICKNAME_PREFIXES = frozenset({
    # Descriptive nickname openings (水浒 style)
    "豹子", "黑旋", "没羽", "花和", "没遮", "急先", "玉麒", "小李",
    "九纹", "双鞭", "双枪", "青面", "插翅", "混江", "活阎",
    "小旋", "铁笛", "黑旋", "浪子", "拼命", "神行",
})


def _is_nickname_or_title(name: str) -> bool:
    """Check if a name looks like a nickname, courtesy name, or title form.

    Delegates to name_authority — single source of truth.
    """
    return name_authority.is_nickname_or_title(name)


def _pick_canonical(members: list[str], freq: dict[str, int],
                    dict_primary_names: set[str] | None = None) -> str:
    """Pick the best canonical name from an alias group.

    Delegates to name_authority.pick_canonical() — single source of truth.
    This wrapper is kept for backward compatibility with _groups_to_map().
    """
    return name_authority.pick_canonical(members, freq, dict_primary_names)


def _groups_to_map(uf: _UnionFind, freq: dict[str, int],
                   dict_primary_names: set[str] | None = None) -> dict[str, str]:
    """Convert Union-Find groups into alias -> canonical mapping."""
    alias_map: dict[str, str] = {}

    for _root, members in uf.groups().items():
        if len(members) <= 1:
            continue
        canonical = _pick_canonical(members, freq, dict_primary_names)
        for member in members:
            if member != canonical:
                alias_map[member] = canonical

    return alias_map
