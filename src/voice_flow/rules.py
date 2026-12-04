"""纯本地中文口语规则清洗、去语气词、去口吃与标点间距规范化。"""

from __future__ import annotations

import re
from typing import Optional

from .dictionary import HotwordDictionary
from .types import PolishStyle

# 仅在句首或逗号等停顿边界出现的纯叹词/犹豫语气词（不误伤正常实词）
_PURE_VOCAL_START_RE = re.compile(
    r"(?:^|(?<=[，,、。！？；;：:\n]))[ \t]*(?:嗯+|呃+|唔+)(?:[，,、；;：:…]+|\.+(?!\d)|[ \t]+|(?=[\u4e00-\u9fffA-Za-z0-9]|$))"
)

# 上下文敏感语气填充词：必须位于边界之后、且紧跟停顿标点或位于句尾逗号后
_CORE_FILLERS = (
    r"怎么说呢|就是说|那个嘛|这个嘛|啊那个|嗯那个|呃那个|那个|就是|额|啊|哦|唉|哎"
)
_EXTENDED_FILLERS = r"然后呢|其实呢|其实吧|对吧|是吧|你看|听我说"

_CORE_FILLER_BOUNDARY_RE = re.compile(
    rf"(?:^|(?<=[，,、。！？；;：:\n]))[ \t]*(?:{_CORE_FILLERS})(?:[，,、；;：:…]+|\.+(?!\d)|(?=[ \t]*$))"
)
_EXTENDED_FILLER_BOUNDARY_RE = re.compile(
    rf"(?:^|(?<=[，,、。！？；;：:\n]))[ \t]*(?:{_EXTENDED_FILLERS})(?:[，,、；;：:…]+|\.+(?!\d))"
)

# 句首无逗号连读高频填充组合（保守剥离，不误伤“那个文件”“这个功能”“然后执行下一步”）
_CONTINUOUS_VOCAL_LEAD_RE = re.compile(
    r"(?:^|(?<=[，,、。！？；;：:\n]))[ \t]*(?:啊+|额+|哦+|唉|哎)(?=[ \t]*(?:嗯|呃|那个|就是说|怎么说呢|然后))"
)
_CONTINUOUS_VOCAL_RE = re.compile(
    r"^[ \t]*(?:嗯+|呃+|额+|啊+|哦+|唉|哎)[ \t]*(?:那个|然后)(?=[我你他她它帮请把给让想要能可写改加删查做调看问试用怎什为])"
)
_CONTINUOUS_DISCOURSE_FILLER_RE = re.compile(
    r"(?:^|(?<=[，,、。！？；;：:\n]))[ \t]*(?:怎么说呢|就是说|那个嘛|这个嘛)(?=[ \t\u4e00-\u9fffA-Za-z0-9]|$)"
)

# 句尾残留口癖（仅在前面有逗号时移除，避免破坏“是这样对吧？”等问句）
_TRAILING_FILLER_RE = re.compile(
    r"[，,、][ \t]*(?:嗯+|呃+|额+|啊|哦|对吧|是吧|就是说|怎么说呢)[。.]?[ \t]*$"
)

# 口吃单字重复：代词/指示词 >= 2 次；常见虚词 >= 3 次（绝不误伤 看看/谢谢/等等/试试）
_PRONOUN_STUTTER_RE = re.compile(r"([我你他她它这那])\1+")
_FUNC_CHAR_STUTTER_RE = re.compile(
    r"([就是要在有要想会能可把被让给和或但因所如])\1{2,}"
)

# 口吃短语重复（允许中间有逗号/空格的纯连接词与起手词）
_CONNECTOR_STUTTER_PHRASES = (
    r"就是说|这个|那个|就是|然后|因为|所以|如果|但是|不过|而且|或者|还是|"
    r"我想|我要|我需要|我想要|帮我|给我|把我|让我|能不能|是不是|有没有"
)
_CONNECTOR_STUTTER_RE = re.compile(
    rf"({_CONNECTOR_STUTTER_PHRASES})(?:[，,、\s]*\1)+"
)

# 紧邻无标点口吃短语重复（保守名单，不误伤“考虑考虑”“研究研究”等合法叠词）
_IMMEDIATE_STUTTER_PHRASES = (
    r"没有|可以|可能|应该|需要|想要|觉得|感觉|其实|当然|主要|比如|好像|"
    r"一直|已经|正在|我们|你们|他们|自己|现在|刚才|这里|那里|怎么|什么|为什么"
)
_IMMEDIATE_STUTTER_RE = re.compile(rf"({_IMMEDIATE_STUTTER_PHRASES})\1+")

# 标点与空格整理
_CH_SPACE_CH_RE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([，。！？；：、）】》」”])")
_SPACE_AFTER_OPEN_PUNCT_RE = re.compile(r"([（【《「“])[ \t]+")
_DUP_PAUSE_PUNCT_RE = re.compile(r"([，,、；;：:])\1+")
_DUP_END_PUNCT_RE = re.compile(r"([。！？])\1+")
_PAUSE_BEFORE_END_PUNCT_RE = re.compile(r"[，,、；;：:]+([。！？])")
_PAUSE_AFTER_END_PUNCT_RE = re.compile(r"([。！？])[，,、；;：:]+")
_LEADING_STRAY_PUNCT_RE = re.compile(r"(?m)^[ \t]*[，,、；;：:。\.…]+")
_TRAILING_DANGLING_PAUSE_RE = re.compile(r"(?m)[，,、；;：:]+[ \t]*$")
_PANGU_ZH_EN_RE = re.compile(r"([\u4e00-\u9fff])([A-Za-z0-9])")
_PANGU_EN_ZH_RE = re.compile(r"([A-Za-z0-9%])([\u4e00-\u9fff])")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def _remove_stutters(text: str) -> str:
    prev = None
    cur = text
    for _ in range(3):
        if cur == prev:
            break
        prev = cur
        cur = _CONNECTOR_STUTTER_RE.sub(r"\1", cur)
        cur = _IMMEDIATE_STUTTER_RE.sub(r"\1", cur)
        cur = _PRONOUN_STUTTER_RE.sub(r"\1", cur)
        cur = _FUNC_CHAR_STUTTER_RE.sub(r"\1", cur)
    return cur


def _remove_fillers(text: str, style: str) -> str:
    prev = None
    cur = text
    is_literal = style == PolishStyle.LITERAL_CLEAN.value
    for _ in range(4):
        if cur == prev:
            break
        prev = cur
        cur = _CONTINUOUS_VOCAL_RE.sub("", cur)
        cur = _CONTINUOUS_VOCAL_LEAD_RE.sub("", cur)
        cur = _PURE_VOCAL_START_RE.sub("", cur)
        cur = _CORE_FILLER_BOUNDARY_RE.sub("", cur)
        cur = _CONTINUOUS_DISCOURSE_FILLER_RE.sub("", cur)
        if not is_literal:
            cur = _EXTENDED_FILLER_BOUNDARY_RE.sub("", cur)
            cur = _TRAILING_FILLER_RE.sub("", cur)
    return cur


def _normalize_punctuation_and_spacing(text: str) -> str:
    cur = _CH_SPACE_CH_RE.sub("", text)
    cur = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cur)
    cur = _SPACE_AFTER_OPEN_PUNCT_RE.sub(r"\1", cur)
    cur = _DUP_PAUSE_PUNCT_RE.sub(r"\1", cur)
    cur = _DUP_END_PUNCT_RE.sub(r"\1", cur)
    cur = _PAUSE_BEFORE_END_PUNCT_RE.sub(r"\1", cur)
    cur = _PAUSE_AFTER_END_PUNCT_RE.sub(r"\1", cur)
    cur = _LEADING_STRAY_PUNCT_RE.sub("", cur)
    cur = _TRAILING_DANGLING_PAUSE_RE.sub("", cur)
    cur = _PANGU_ZH_EN_RE.sub(r"\1 \2", cur)
    cur = _PANGU_EN_ZH_RE.sub(r"\1 \2", cur)
    cur = _MULTI_SPACE_RE.sub(" ", cur)
    lines = [line.strip() for line in cur.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def clean_transcript_rules(
    text: str,
    style: str = PolishStyle.AI_PROMPT.value,
    dictionary: Optional[HotwordDictionary] = None,
) -> str:
    """按给定风格对中文语音转写做离线规则清洗、词典纠错与混排规范化。"""
    if not text or not text.strip():
        return ""

    cur = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    cur = _remove_stutters(cur)
    cur = _remove_fillers(cur, style=style)
    # 去除语气词后可能再次暴露相邻重复（例如“这个，嗯，这个”）
    cur = _remove_stutters(cur)

    if dictionary is not None:
        cur = dictionary.apply(cur)

    cur = _normalize_punctuation_and_spacing(cur)
    return cur
