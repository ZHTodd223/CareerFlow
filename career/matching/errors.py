"""岗位匹配模块可向用户说明的错误。

错误只表达"调用方用错"：输入不是已确认画像、不是统一岗位、参照日非法、未授权。
模型失败**不**抛异常，而是通过 ``JobMatchExplanation.status`` 表达 —— 失败时仍需
带回未受影响的 L1 匹配结果，异常做不到这一点。
"""


class MatchingError(ValueError):
    """岗位匹配流程可向用户说明的错误基类。"""


class MatchingInputError(MatchingError):
    """输入不足或类型不符：不是已确认画像、不是岗位、参照日非法。"""


class MatchingConsentRequired(MatchingError):
    """未获得把简历画像与岗位数据发送给外部模型的明确授权。"""
