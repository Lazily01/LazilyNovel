"""只从明示原句提取状态候选。跨场景、别名与回忆等歧义交给作者核对。"""

from __future__ import annotations

import re

from shared.chinese_numbers import parse_integer

_ROLE = r"保安|刑警|医生|教师|警察|司机|律师|护士|记者|店主|队长|警官|仓管|掌柜|长老|将军"
_ALIAS = r"(?:老|小)[\u4e00-\u9fff]|[\u4e00-\u9fff](?:队|警官)"
_CLOTH = r"外套|大衣|风衣|夹克|披风|西装|长袍"
_WEAR = re.compile(rf"(没穿|未穿|脱下|脱掉|穿上|穿着|披上)(?:了)?(?:一件)?(?:深色|黑色|灰色|白色)?({_CLOTH})")
_TRANSFER = re.compile(
    r"(?:一把|顺手|急忙|悄悄|赶紧)?(?:把|将)(?:那|这)?(?:唯一的?|仅有的?)?([零〇一二两三四五六七八九十百千万0-9]{1,12}[个本枚把张件台])?"
    r"([\u4e00-\u9fff]{1,10}?)(?:拍了照，|拍照后，?|折起来|叠好|折好|卷好)?(交给|递给|还给|塞进|装进|收进|放入)(?:了)?([\u4e00-\u9fff]{2,12})"
)
_CONDITION = re.compile(r"冷却|还需.{0,8}(?:天|小时|分钟)|耗尽|使用.{0,5}次|受伤|骨折|缠着|伤势|单穿|只穿")
_PLACE = re.compile(
    r"(?:走进|闯入|潜入|来到|进入|抵达|赶到|打开|撬开|找到|发现|夜探|夜闯|重访|前往)(?:了)?([\u4e00-\u9fff0-9]{2,10}?(?:集装箱|码头|仓库|暗室|诊室|地下室|密室|会所|大厦|遗迹|秘境|宫殿|禁地|实验室|保险柜|档案室))"
)
_ACTION = r"走进|闯入|潜入|来到|进入|抵达|赶到|打开|撬开|找到|发现|踏入|推开|钻进"


_NUMBER = r"[零〇一二两三四五六七八九十百千万0-9]+(?:\.[0-9]+)?"
_CASH = re.compile(
    rf"(?:数出|掏出|拿出|抽出|递来|递过|拍出)(?:了)?({_NUMBER})张(一百|五十|二十|十|100|50|20|10)(?:元的?|的|块的|块钞票|元钞票|元纸币)"
    rf"[^。！？]{{0,45}}(?:[。！？]\s*[“「]?[^！？”」\n]{{0,45}}?)?(?:合计|一共|总计|共计|佣金|工资|报酬|货款|现金|付了|付过|交了|结了|转了|垫了|抵了)[，：是 ]*({_NUMBER})(?:[元块]|，现金)?"
)
_BALANCE = re.compile(
    rf"(?:手里|身上|卡里|账上|余额)?(?:还剩|剩下|原有|现有)(?:下)?({_NUMBER})(?:元|块)?[^，,。！？\n]{{0,8}}[，,][^。！？\n]{{0,20}}?(?:扣掉|扣除|花了|付了|转出|减去|取出)({_NUMBER})(?:元|块)?[^，,。！？\n]{{0,8}}[，,][^。！？\n]{{0,16}}?(?:还剩|剩下|余下|只剩|结余|余额)(?:下)?({_NUMBER})(?:元|块)?"
)
_VOUCHER_LINE = re.compile(
    rf"(?:约定|预估|估价|报价|核实|核算|实收|收到|到手|预付|定金|付了|付清|转出|余额|还剩|剩下|结余|佣金|工资|报酬|收条|借条|凭据|发票|回单)[^。！？\n]{{0,40}}?{_NUMBER}(?:元|块|万|千|百|张|份|页|笔)?"
)
_ORDINAL = re.compile(rf"({_NUMBER})(张|枚|件|本|只|把|台)(?:里头|当中|之中|里面)[^。！？]{{1,32}}。\s*第({_NUMBER})\2")
_DIGIT_WORD = {"五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9}
_WAN_AMOUNT = re.compile(
    r"(?:差额|相差|亏空|缺口|合计|总计|约|一共|至少|手术费|欠款|赔偿|高达|只有|还要|要)[^。！？\n]{0,8}?([零〇一二两三四五六七八九十百千0-9]+(?:\.[0-9]+)?)万"
)
_AMT_TOKEN = r"([零〇一二两三四五六七八九十百千万0-9]+(?:\.[0-9]+)?(?:万|千|百)?(?:块|元)?)"
_HAVE_AMOUNT = re.compile(
    rf"(?:一共|总共|合计|手里|面前(?:是|有)|攒了|凑了|现有|已有)[^。！？\n]{{0,6}}?{_AMT_TOKEN}"
)
_NEED_AMOUNT = re.compile(
    rf"(?:费用|手术费|学费|房租|欠款|债务|目标)(?:是|为|要|需|共|约|高达|得)?[^。！？\n]{{0,6}}?{_AMT_TOKEN}"
)
_SHORT_AMOUNT = re.compile(
    rf"(?:还差|仍差|只差|缺口(?:是|为|有)?)[^。！？\n]{{0,6}}?{_AMT_TOKEN}"
)
_KEY_FEE = re.compile(
    r"(手术费|月薪|年薪|底薪|房租|学费|彩礼|悬赏|债务|欠款|定金|预付)(?:需要|只要|还得|还要|至少|竟高达|高达|一共|才|只有|竟要|差|要|约|是|为|达){0,3}([零〇一二两三四五六七八九十百千0-9]+(?:\.[0-9]+)?)(万|千|百|块|元)?"
)
_NON_NAME_CHARS = frozenset("主作老小他她它你我这那谁某该其当若因但而于在从和与及被把给")
_FATHER_PATTERN = re.compile(
    r"(?:^|[，。；：、\s])([\u4e00-\u9fff])([\u4e00-\u9fff]{1,2})(?:是|为)?(?:[^。！？\n]{0,8}?)(?:的儿子|单亲父亲|是[\u4e00-\u9fff]{1,3}的(?:父亲|爹))"
)


def _status_tag(sentence: str) -> str:
    if re.search(r"已付|付了|付清|交了|转出|扣掉|扣除|花了|垫了", sentence):
        return "已付"
    if re.search(r"实收|收到|到手|结清|发了|打款|入账|预付|定金", sentence):
        return "已收"
    if re.search(r"还剩|剩下|余下|结余|余额", sentence):
        return "结余"
    if re.search(r"核实|核算|清点|对账|复核|查清", sentence):
        return "核实"
    if re.search(r"约定|预估|估价|报价|口头|打算|谈妥", sentence):
        return "约定/预估"
    return "凭证"


def money_ledger(text: str) -> list[str]:
    """从上章正文提取带状态标签（约定/预估、核实、已收、已付、结余、凭证）的金额与单据行。"""
    entries: list[str] = []
    seen: set[str] = set()
    for sentence in sentences(text):
        if not re.search(r"\d|[一二两三四五六七八九十百千万]", sentence):
            continue
        if not _VOUCHER_LINE.search(sentence):
            continue
        if not re.search(r"元|块|万|千|百|佣金|工资|余额|还剩|收条|借条|凭据|回单|定金|预付|发票", sentence):
            continue
        cleaned = " ".join(sentence.split())
        if len(cleaned) > 96:
            cleaned = cleaned[:40] + "…" + cleaned[-52:]
        if cleaned in seen:
            continue
        seen.add(cleaned)
        entries.append(f"[{_status_tag(sentence)}] {cleaned}")
    # 保留最后出现的 4 条（最新结余与凭证优先）
    return entries[-4:]


def _quantity_conflicts(body: str):
    for m in _ORDINAL.finditer(body):
        total, index = parse_integer(m[1]), parse_integer(m[3])
        if total and index and index > total:
            yield "序号超出前述数量", m[0], f"此前只有{total}{m[2]}，随后出现第{index}{m[2]}，请核对是否同一批。"
    for m in _CASH.finditer(body):
        count, unit, amount = (parse_integer(v) for v in m.groups())
        if count and unit and amount and count * unit != amount:
            yield (
                "核对现金张数与总额",
                m[0],
                f"{count} 张 × {unit} 元等于 {count * unit} 元，后文金额为 {amount} 元，请核对是否同一笔款。",
            )
    for m in _BALANCE.finditer(body):
        before, spent, after = (parse_integer(v) for v in m.groups())
        if before is not None and spent is not None and after is not None:
            if before >= spent and abs((before - spent) - after) > 10:
                yield (
                    "核对余额加减",
                    m[0],
                    f"{before} - {spent} = {before - spent}，文中写余 {after}，请核对金额计算。",
                )
    # 差额/金额与“六位数/七位数”量级不一致（取离“X位数”最近的一个万级金额，支持小数）
    sents = sentences(body)
    for i, s in enumerate(sents):
        dm = re.search(r"([五六七八九56789])位数", s)
        if not dm:
            continue
        expected_digits = _DIGIT_WORD.get(dm[1])
        window_text = "。".join(sents[max(0, i - 2) : i + 1])
        matches = list(_WAN_AMOUNT.finditer(window_text))
        if not matches or not expected_digits:
            continue
        wm = matches[-1]
        wan = _parse_decimal(wm[1])
        if wan and wan > 0:
            actual_digits = len(str(int(round(wan * 10000))))
            if actual_digits != expected_digits:
                yield (
                    "核对金额位数",
                    s[:100],
                    f"邻近提到 {wm[1]} 万（{actual_digits} 位数），此处写作「{dm[0]}」，请核对。",
                )
    # 现有总额 vs 目标费用 vs 声称“还差”（跨 1~2 句窗口，必须均带明确金额单位）
    for i in range(len(sents)):
        window_sents = sents[i : i + 2]
        win = "。".join(window_sents)
        if re.search(r"如果|要是|假如|假设", win):
            continue
        hm = _HAVE_AMOUNT.search(win)
        nm = _NEED_AMOUNT.search(win)
        sm = _SHORT_AMOUNT.search(win)
        if not (hm and nm and sm):
            continue
        if not (nm.start() < sm.start()):
            continue
        have = _parse_amount_token(hm[1])
        need = _parse_amount_token(nm[1])
        short = _parse_amount_token(sm[1])
        if have is None or need is None or short is None or min(have, need, short) <= 0:
            continue
        if have >= need:
            yield (
                "核对收支差额",
                win[:120],
                f"前文现有 {hm[1]}（已不低于 {nm[1]}），后文仍写「{sm[0]}」，请核对是否算错。",
            )
        elif abs((need - have) - short) > max(100.0, need * 0.05):
            yield (
                "核对收支差额",
                win[:120],
                f"{nm[1]} - {hm[1]} = {int(round(need - have))} 元，后文写「{sm[0]}」，请核对。",
            )


def _parse_amount_token(raw: str) -> float | None:
    """解析带单位的口语/阿拉伯金额（如 三万五、两万六、2.6万、20000元）。"""
    s = (raw or "").strip()
    if not s or not any(u in s for u in "万千百块元"):
        return None
    if s in ("万", "千", "百", "千万", "万一"):
        return None
    s = s.rstrip("块元")
    if not s:
        return None
    dm = re.fullmatch(r"(\d+(?:\.\d+)?)(万|千|百)?", s)
    if dm:
        return _to_yuan(dm[1], dm[2] or "")
    val = parse_integer(s)
    return float(val) if val is not None and val > 0 else None


def _parse_decimal(num_text: str) -> float | None:
    if re.fullmatch(r"\d+(?:\.\d+)?", num_text):
        return float(num_text)
    val = parse_integer(num_text)
    return float(val) if val is not None else None


def _to_yuan(num_text: str, unit: str) -> float | None:
    val = _parse_decimal(num_text)
    if val is None or val <= 0:
        return None
    mult = {"万": 10000, "千": 1000, "百": 100}.get(unit, 1)
    return val * mult


def _anchor_conflicts(body: str, anchor_text: str):
    if not anchor_text:
        return
    anchored: dict[str, tuple[float, str]] = {}
    for m in _KEY_FEE.finditer(anchor_text):
        if m[1] in ("定金", "预付"):
            continue
        yuan = _to_yuan(m[2], m[3] or "")
        if yuan is not None and yuan >= 100:
            anchored.setdefault(m[1], (yuan, m[0]))
    if anchored:
        for s in sentences(body):
            for m in _KEY_FEE.finditer(s):
                yuan = _to_yuan(m[2], m[3] or "")
                if yuan is None or yuan < 100 or m[1] not in anchored:
                    continue
                base, base_src = anchored[m[1]]
                if base != yuan and max(base, yuan) / min(base, yuan) >= 1.5:
                    yield (
                        "continuity",
                        f"核对「{m[1]}」金额",
                        s,
                        f"设定/前提中写为「{base_src}」，正文写作「{m[0]}」，请核对是否误漂。",
                    )
    # 排除否定句与常见非姓氏首字；兼容“爹”与“叔叔/伯伯”
    father_surnames: set[str] = set()
    for s in sentences(anchor_text):
        if re.search(r"不是|并非|不像|假装", s):
            continue
        for m in _FATHER_PATTERN.finditer(s):
            if m[1] not in _NON_NAME_CHARS:
                father_surnames.add(m[1])
    if father_surnames:
        for s in sentences(body):
            for sur in father_surnames:
                for kin in (f"你{sur}叔叔", f"你{sur}伯伯"):
                    if kin in s:
                        yield (
                            "character",
                            f"核对称谓「{kin}」",
                            s,
                            f"设定中 {sur} 姓角色疑似当事人父亲，此处称「{kin}」，请核对说话对象。",
                        )


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？\n]", text) if s.strip()]


# 用实际登场的称谓匹配动作主体；同一简称可能属于多人时不自动归并。
def _names_in_text(names: list[str], text: str) -> list[str]:
    names = list(dict.fromkeys(n for n in names if n))
    aliases: dict[str, list[str]] = {}
    for name in names:
        if len(name) >= 4:
            for length in (2, 3):
                short = name[-length:]
                if short not in names and short in text:
                    aliases.setdefault(short, []).append(name)
    return sorted(names + [k for k, v in aliases.items() if len(v) == 1], key=len, reverse=True)


def _subject(clause: str, names: list[str], fallback: str = "") -> str:
    hits = [(clause.rfind(n) + len(n), len(n), n) for n in names if n in clause]
    if hits:
        return max(hits)[2]
    stripped = clause.strip()
    if not stripped or stripped.startswith(("他", "她", "又", "便", "随即", "随后", "然后", "接着", "立刻", "马上", "顺手", "赶紧", "一把")):
        return fallback
    # 若前面明确写了另一个未登记在人物表里的施事名词（如“差役把……”），不要错归给上一句角色
    return ""


_HOLD = re.compile(
    r"把(?:那|这)?(?:一?[个本枚把张件台])?([一-鿿]{2,8}?)(?:攥|握|捏|抓|藏|揣)(?:紧|住|在|进|入)"
)
_PICKUP = re.compile(
    r"(拿着|攥着|握着|捏着|取走|带走|拿走|接过|拿回|取回|夺回|收回|揣着|举着|掏出|带着)"
    r"(?:了)?(?:那|这)?(?:一?[个本枚把张件台])?([一-鿿]{2,8}?)(?=和|与|从|去|在|走|进|回|离开|$)"
)
_NONFACT = re.compile(r"如果|以为|假如|打算|想要|没有|没能|并未|不曾|准备|听说|回忆|梦见|[“「]")


def _item_moves(sentence: str, names: list[str], previous: str):
    """在每个分句内找主语，物品不从受事人、称谓或假设中生成。"""
    actor = previous
    if re.search(r"假如|如果|要是|梦见|听说", sentence):
        return
    # 剔除引号内的台词，避免句中带对话导致整句真实动作（如攥紧钥匙）被丢弃
    narration = re.sub(r"[“「][^”」]*[”」]", "，", sentence)
    for clause in re.split(r"[，,；;：:]", narration):
        if not clause or _NONFACT.search(clause):
            continue
        for pattern in (_TRANSFER, _HOLD, _PICKUP):
            match = pattern.search(clause)
            if not match:
                continue
            prefix = clause[:match.start()]
            if re.search(r"没|别|不准|未曾|不要|不肯|拒绝|能否|另一|第二", prefix[-5:]):
                continue
            subject = _subject(prefix, names, actor)
            count = dest = ""
            if pattern is _TRANSFER:
                count, obj, verb, dest = match.groups()
                if obj.startswith(("这把", "那把")):
                    obj = obj[2:]
            elif pattern is _HOLD:
                obj, verb = match[1], "持有"
            else:
                verb, obj = match.groups()
            # 清理“一把将怀里的册子”残留的介词和定语
            if "的" in obj and pattern is _TRANSFER:
                obj = obj.rsplit("的", 1)[-1]
            if not obj or any(n == obj or (len(n) >= 2 and n in obj) for n in names) or obj in {"她", "他", "人", "自己", "对方", "大家", "众人", "他们", "她们", "少年", "女孩", "姑娘", "学徒", "老头"}:
                continue
            if re.search(r"副本|复印件|另一|第二|备用|两把|两本|视线|目光|呼吸|味道|血味|的手|的指|了|^(?:将|把|他|她|这时|从|向|给)", obj):
                continue
            if pattern is _PICKUP and re.search(r"的|紧|着|慢|轻|快|地|打算|还没|不|会", obj):
                continue
            transfer = verb in ("交给", "递给", "还给")
            owner = next((n for n in names if dest.startswith(n)), "") if transfer else subject
            if not owner and not dest:
                continue
            yield obj, owner, count or "", "" if transfer else dest, verb
            break
        if any(clause.startswith(n) for n in names):
            actor = next(n for n in names if clause.startswith(n))


def _item_warning(obj: str, sentence: str, owner: str, actor: str, names: list[str]) -> bool:
    if not owner or obj not in sentence or _NONFACT.search(sentence):
        return False
    if re.search(r"另一本|另一把|另一件|第二把|副本|复印件|备用|接过|归还|取回|拿回|交还|转交|递给|交给|还给", sentence):
        return False
    # 明示从谁那里取得，比猜测代词指向更可靠。
    for name in names:
        if owner.endswith(name) or name.endswith(owner):
            continue
        source = rf"从{re.escape(name)}.{{0,9}}(?:取|拿|摸|抽|掏)"
        if re.search(source, sentence):
            return True
    if not actor or actor not in sentence or owner.endswith(actor) or actor.endswith(owner):
        return False
    return bool(re.search(
        rf"{re.escape(actor)}[^，。]{{0,8}}(?:怀里|手中|手里|掏出|揣着|拿着|握着|攥着|抽出|带着|用)"
        rf"[^，。]{{0,6}}{re.escape(obj)}", sentence,
    ))


def state_evidence(text: str, names: list[str]) -> dict:
    """只保留有直接证据的最新动作，不推测没有写出的数量、冷却或持有人。"""
    names = _names_in_text(names, text)
    items: dict[str, dict] = {}
    worn: dict[str, str] = {}
    conditions: list[str] = []
    actor = ""
    for sentence in sentences(text):
        if re.search("次日|翌日|换好衣服|几天后|第二天", sentence):
            worn.clear()
            actor = ""
        previous = actor
        actor = min((n for n in names if n and n in sentence), key=sentence.index, default=actor)
        for match in _WEAR.finditer(sentence):
            worn[actor + match[2]] = sentence[:100]
        if _CONDITION.search(sentence):
            conditions.append(sentence[:100])
        for obj in list(items):
            if obj in sentence and re.search("接过|取回|夺回|拿回|归还|交还|销毁", sentence):
                del items[obj]
        for obj, holder, count, container, _ in _item_moves(sentence, names, previous):
            items.pop(obj, None)
            items[obj] = {
                "object": obj, "quantity": count, "holder": holder, "container": container,
                "quote": sentence[:100],
            }
    return {"items": list(items.values())[-5:], "clothing": list(worn.values())[-3:], "conditions": conditions[-3:]}


def snapshot(text: str, names: list[str] | None = None) -> str:
    evidence = state_evidence(text, names or [])
    groups = [[item["quote"] for item in evidence["items"]], evidence["clothing"], evidence["conditions"]]
    parts = [group[-1][:68] for group in groups if group]
    ledger = money_ledger(text)
    if ledger:
        parts.append("金额与凭证（原句）：" + " | ".join(ledger))
    return "；".join(parts)


def _roles(text: str, names: list[str]) -> dict[str, str]:
    aliases = "|".join(re.escape(n) for n in names if len(n) >= 2)
    names_re = f"{aliases}|{_ALIAS}" if aliases else _ALIAS
    roles = {}
    for m in re.finditer(rf"({_ROLE})(?:队的|的)?({names_re})", text):
        roles[m[2]] = m[1]
    for m in re.finditer(rf"({names_re})(?:是|是个|这名|是名|是位)({_ROLE})", text):
        roles[m[1]] = m[2]
    return roles


def future_locations(nodes: list[dict], current: str) -> dict[str, int]:
    future = {}
    for n in nodes:
        text = str(n.get("story") or n.get("summary") or "")
        terms = [m[1] for m in _PLACE.finditer(text)]
        extra = n.get("exclusive_locations")
        if isinstance(extra, list):
            terms.extend(t for t in extra if isinstance(t, str) and 3 <= len(t) <= 30)
        for term in terms:
            if term not in current:
                future.setdefault(term, int(n["number"]))
    return future


def check_continuity(
    body: str,
    history: list[str],
    names: list[str],
    future: dict[str, int],
    *,
    anchor_text: str = "",
) -> list[dict]:
    issues: list[dict] = []

    seen_keys: set[tuple[str, str]] = set()

    def warn(cat: str, title: str, quote: str, reason: str) -> None:
        key = (title, (quote or "")[:24])
        if key not in seen_keys:
            seen_keys.add(key)
            issues.append(
                dict(
                    category=cat,
                    severity="warning",
                    title=title,
                    quote=quote[:150],
                    description=reason,
                    suggestion="核实原文，必要时补足交接、时间变化或身份说明。",
                )
            )

    for title, quote, reason in _quantity_conflicts(body):
        warn("logic", title, quote, reason)
    for cat, title, quote, reason in _anchor_conflicts(body, anchor_text):
        warn(cat, title, quote, reason)
    # 粗时间段冲突：上章明确是深夜/十一点登门，本章却说“白天来过/白天来取”
    if history:
        prev_recent = "\n".join(t for t in history[-2:] if t)
        night_hit = re.search(r"(?:晚上[九十十一二两0-9]{1,2}点|深夜|半夜|夜里[九十十一二两0-9]{1,2}点)", prev_recent)
        has_day_prev = re.search(r"(?:白天|上午|中午|下午)(?:[^。！？\n]{0,8})(?:来过|来取|登门|上门|推门|进来)", prev_recent)
        if night_hit and not has_day_prev:
            for s in sentences(body):
                if re.search(r"白天(?:来过|来取|登门|上门|来找)", s) and not re.search(r"前几天|以前|那天|上次|另一天", s):
                    warn(
                        "continuity",
                        "核对见面时段",
                        s,
                        f"前文记录会面在「{night_hit[0]}」，此处写作「白天」，请核对是否存在另一次白天来访。",
                    )
        # 唯一编号重复：世界规则写了“仅此一卷/唯一一份”，后文却出现第二份/另一卷同编号原件
        if re.search(r"仅此一[卷份张本枚]|只有一[卷份张本枚]|唯一[^。！？\n]{0,6}[卷份张本枚]", anchor_text or ""):
            prev_codes = set(
                re.findall(
                    r"(?<![A-Za-z0-9])[A-Z]{1,3}-\d{2,5}(?![A-Za-z0-9])",
                    "\n".join(t for t in history[-4:] if t),
                )
            )
            if prev_codes:
                cur_sents = sentences(body)
                for idx, s in enumerate(cur_sents):
                    win = "。".join(cur_sents[max(0, idx - 2) : idx + 1])
                    hit_code = next((c for c in prev_codes if c in s), None)
                    if hit_code and re.search(r"另一[卷份张本枚]|第二[卷份张本枚]|几[卷份]|还有一[卷份张本枚]|又拿出", win):
                        warn(
                            "continuity",
                            "核对唯一物件规则",
                            s,
                            f"设定要求唯一原件，此处再次出现同编号「{hit_code}」的多份/另一件，请核对是否冲突。",
                        )
    prior = "\n".join(history[-3:])
    roles = _roles(prior, names)
    absent: dict[tuple[str, str], str] = {}
    carried: dict[str, tuple[str, str]] = {}
    known = _names_in_text(names, prior + body)
    hist_window = [(False, t) for t in history[-3:] if t]
    for current, text in [*hist_window, (True, body)]:
        actor = ""
        for s in sentences(text):
            if re.search("次日|翌日|换好衣服|几天后|第二天", s):
                absent.clear()
            previous = actor
            mentioned = [n for n in known if n in s]
            if mentioned:
                actor = min(mentioned, key=s.index)
            for name, role in _roles(s, known).items():
                old = roles.get(name)
                if current and old and old != role and not {old, role} <= {"警察", "警官", "刑警", "队长"}:
                    warn("character", f"核对称呼「{name}」", s, f"此前身份为{old}，此处为{role}，请核实是否同一人。")
                roles[name] = role
            for m in _WEAR.finditer(s):
                key = (actor, m[2])
                if m[1] in ("没穿", "未穿", "脱下", "脱掉"):
                    absent[key] = s[:72]
                else:
                    absent.pop(key, None)
            if current:
                for (owner, coat), evidence in absent.items():
                    if actor == owner and re.search(coat + r"(?:的)?(?:内袋|衣袋|口袋|兜)", s):
                        warn("continuity", f"核对{coat}去向", s, f"此前写到「{evidence}」，未见重新穿上或取回的过程。")
                for term, number in future.items():
                    if (
                        term in s
                        and re.search(rf"(?:{_ACTION}).{{0,5}}{re.escape(term)}", s)
                        and not re.search("听说|准备|计划|明天|如果|想要|曾经|回忆|梦见|没能|没有|“", s)
                    ):
                        warn(
                            "blueprint",
                            f"核对第{number}章地点",
                            s,
                            f"「{term}」的实际进入或发现可能提前，口头提及可忽略。",
                        )
            for obj, (owner, evidence) in list(carried.items()):
                if obj not in s:
                    continue
                if current and _item_warning(obj, s, owner, actor, known):
                    warn("continuity", f"核对{obj}归属", s,
                         f"上次持有或交接为「{evidence}」，请确认是否转手或另有一件。")
                if re.search(r"归还|取回|夺回|拿回|交还|销毁", s):
                    carried.pop(obj)
            for obj, holder, _, _, verb in _item_moves(s, known, previous):
                if verb in ("交给", "递给", "还给") or holder:
                    carried[obj] = (holder, s[:100])
    return issues[:6]
