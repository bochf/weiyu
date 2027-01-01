"""面向用户的错误。message 会原样显示在网页上，所以必须是中文、说清楚怎么办。"""


class AnalysisError(Exception):
    """分析无法完成。status 是返回给前端的 HTTP 状态码。"""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status
